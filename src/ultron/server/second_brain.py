"""Ultron's second brain: one searchable store, on this Mac, of what the user knows.

Sources: Apple Notes, every conversation with Ultron (the shared history), the facts
the user asked Ultron to remember, web pages they save, and the documents in
~/Documents/Ultron Brain (txt, md, pdf, docx, rtf, html). A background sync keeps it
current every few minutes; unchanged documents are skipped, deleted ones removed.

Built on the framework's KnowledgeStore + IngestionPipeline + HybridSearch (keyword
and meaning search). Meaning search uses Apple's on-device sentence embeddings
(NaturalLanguage): no Ollama, nothing leaves the Mac. Only the few snippets that
match a question go to the model answering it.
"""

from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from ultron.connectors._stubs import Document
from ultron.connectors.hybrid_search import HybridSearch
from ultron.connectors.pipeline import IngestionPipeline
from ultron.connectors.store import KnowledgeStore
from ultron.core.paths import get_config_dir
from ultron.server.ultron_safety import redact

logger = logging.getLogger(__name__)

DB_PATH = get_config_dir() / "second-brain.db"
BRAIN_DIR = Path.home() / "Documents" / "Ultron Brain"
_FILE_TYPES = {
    ".txt",
    ".md",
    ".markdown",
    ".pdf",
    ".docx",
    ".doc",
    ".rtf",
    ".html",
    ".htm",
    ".odt",
}
_MAX_FILE_BYTES = 10_000_000
# Sources a sync owns (and prunes); saved web pages are only ever added by the user.
_SYNCED = ("notes", "ultron-chat", "memory", "files")
_lock = threading.Lock()


# -- meaning search: Apple's on-device sentence embeddings ---------------------------


class AppleEmbedder:
    """The framework's embedder interface over NaturalLanguage's sentence embedding."""

    model_version = "apple-nl:sentence-en"

    def __init__(self) -> None:
        import NaturalLanguage as NL  # pyobjc-framework-NaturalLanguage (macos extra)

        self._emb = NL.NLEmbedding.sentenceEmbeddingForLanguage_(NL.NLLanguageEnglish)
        self.dim = int(self._emb.dimension()) if self._emb else None

    def is_available(self) -> bool:
        return self._emb is not None

    def embed(self, text: str) -> Optional[bytes]:
        import numpy as np

        vec = (
            self._emb.vectorForString_(" ".join(text.split())[:2000])
            if self._emb
            else None
        )
        if not vec:
            return None
        arr = np.asarray(vec, dtype=np.float32)
        norm = float(np.linalg.norm(arr))
        return (arr / norm if norm else arr).tobytes()

    def embed_batch(self, texts: list[str]) -> list[Optional[bytes]]:
        return [self.embed(t) for t in texts]


_EMB: dict[str, Any] = {}


def _embedder() -> Any:
    """Apple's embedder on a Mac (keyword search only elsewhere)."""
    if "e" not in _EMB:
        try:
            e = AppleEmbedder() if sys.platform == "darwin" else None
            _EMB["e"] = e if e and e.is_available() else None
        except Exception as exc:  # no NaturalLanguage: keyword search still works
            logger.warning("Second brain: meaning search off (%s)", exc)
            _EMB["e"] = None
    return _EMB["e"]


# -- sources ---------------------------------------------------------------------------


def notes_docs() -> Optional[list[Document]]:
    """Every Apple Note, or None when Notes can't be read (then nothing is pruned)."""
    if sys.platform != "darwin":
        return []
    from ultron.server import mac_notes

    try:
        notes = mac_notes.all_notes()
    except Exception as exc:
        logger.warning("Second brain: Notes skipped (%s)", str(exc)[:120])
        return None
    return [
        Document(
            doc_id=f"notes:{n['id']}",
            source="notes",
            doc_type="note",
            title=n["title"],
            content=n["text"],
            timestamp=n["modified"],
        )
        for n in notes
        if n["text"].strip()
    ]


def _history_path() -> Path:
    return get_config_dir() / "ultron_history.jsonl"


def chat_docs() -> list[Document]:
    """Conversations with Ultron (HUD, Mac app, phone): one entry per question and
    answer, so a search shows the right exchange and when it happened."""
    path = _history_path()
    if not path.exists():
        return []
    docs: list[Document] = []
    turn: list[dict[str, Any]] = []

    def flush() -> None:
        if not turn:
            return
        first = turn[0]
        when = datetime.fromtimestamp(float(first.get("ts", 0)))
        asked = next(
            (str(e.get("text", "")) for e in turn if e.get("role") == "user"), ""
        )
        who = {"user": "You"}
        lines = [
            f"{who.get(e.get('role'), 'Ultron')}: {str(e.get('text', '')).strip()}"
            for e in turn
        ]
        docs.append(
            Document(
                doc_id=f"ultron-chat:{first.get('id') or when.timestamp()}",
                source="ultron-chat",
                doc_type="conversation",
                title=f"Ultron chat, {when:%a %d %b %H:%M}: {asked.strip()[:60]}",
                content="\n".join(lines),
                timestamp=when,
            )
        )
        turn.clear()

    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("role") == "user":
            flush()  # a new question starts a new exchange
        turn.append(e)
    flush()
    return docs


def memory_docs() -> list[Document]:
    """The facts the user asked Ultron to remember."""
    from ultron.server import assistant_tools

    return [
        Document(
            doc_id="memory:" + hashlib.sha1(fact.encode()).hexdigest()[:16],
            source="memory",
            doc_type="fact",
            title="Something you asked Ultron to remember",
            content=fact,
        )
        for fact in assistant_tools.memory_facts(500)
    ]


def _file_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md", ".markdown"):
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        try:
            from Foundation import NSURL
            from Quartz import PDFDocument  # PDFKit, part of pyobjc's Quartz

            doc = PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
            return str(doc.string() or "") if doc else ""
        except Exception:
            return ""
    if sys.platform == "darwin":  # docx, doc, rtf, html, odt: macOS converts them
        r = subprocess.run(
            ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return r.stdout if r.returncode == 0 else ""
    return ""


def folder_docs() -> list[Document]:
    """The documents the user keeps in ~/Documents/Ultron Brain (made if missing)."""
    try:
        BRAIN_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    docs = []
    for path in sorted(BRAIN_DIR.rglob("*"))[:2000]:
        if (
            not path.is_file()
            or path.suffix.lower() not in _FILE_TYPES
            or path.name.startswith(".")
            or path.stat().st_size > _MAX_FILE_BYTES
        ):
            continue
        try:
            text = _file_text(path)
        except Exception as exc:
            logger.warning("Second brain: couldn't read %s (%s)", path.name, exc)
            continue
        if text.strip():
            docs.append(
                Document(
                    doc_id=f"files:{path.relative_to(BRAIN_DIR)}",
                    source="files",
                    doc_type="document",
                    title=path.stem,
                    content=text,
                    timestamp=datetime.fromtimestamp(path.stat().st_mtime),
                )
            )
    return docs


# -- the store -------------------------------------------------------------------------


def _doc_ids(store: KnowledgeStore, source: str) -> set[str]:
    rows = store._conn.execute(  # noqa: SLF001 -- no public listing in the store
        "SELECT DISTINCT doc_id FROM knowledge_chunks WHERE source = ?", (source,)
    ).fetchall()
    return {r[0] for r in rows}


def sync() -> dict[str, int]:
    """Bring the store up to date; per source, the number of documents (-1: skipped)."""
    sources = {
        "notes": notes_docs,
        "ultron-chat": chat_docs,
        "memory": memory_docs,
        "files": folder_docs,
    }
    counts: dict[str, int] = {}
    with _lock, KnowledgeStore(DB_PATH) as store:
        pipeline = IngestionPipeline(store, embedder=_embedder())
        for name, read in sources.items():
            try:
                docs = read()
            except Exception as exc:
                logger.warning("Second brain: %s failed (%s)", name, str(exc)[:120])
                docs = None
            if docs is None:  # couldn't read it: keep what's stored
                counts[name] = -1
                continue
            pipeline.ingest(docs)
            gone = _doc_ids(store, name) - {d.doc_id for d in docs}
            for doc_id in gone:
                store.delete(doc_id)
            counts[name] = len(docs)
    return counts


def search(query: str, limit: int = 6) -> list[dict[str, Any]]:
    """The best matches, each with where it came from. Keyword matches weigh more
    than meaning (Apple's sentence vectors are useful but rough), and at most two
    pieces come from one document, so one long note can't fill every slot."""
    with _lock, KnowledgeStore(DB_PATH) as store:
        hits = HybridSearch(
            store, _embedder(), bm25_weight=0.7, vector_weight=0.3
        ).search(query, limit=limit * 6)
    per_doc: dict[str, int] = {}
    out = []
    for h in hits:
        if per_doc.get(h.document_id, 0) >= 2:
            continue
        per_doc[h.document_id] = per_doc.get(h.document_id, 0) + 1
        out.append(
            {
                "title": h.title,
                "source": h.source,
                "date": h.timestamp[:10],
                # notes can hold API keys and codes: never send those on
                "snippet": redact(h.content_snippet),
                "url": h.url,
            }
        )
        if len(out) == limit:
            break
    return out


# -- saved web pages -------------------------------------------------------------------


def _public(url: str) -> bool:
    """Only http(s) pages on the public internet, never this Mac or the home network."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parts.hostname, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            return False
    return True


def _fetch_page(url: str) -> tuple[str, str]:
    """(title, text) of a public web page."""
    with httpx.Client(follow_redirects=True, timeout=20) as client:
        r = client.get(url, headers={"User-Agent": "Ultron (personal assistant)"})
        if not _public(str(r.url)):  # a redirect to a local address
            raise ValueError("it redirected somewhere private")
        r.raise_for_status()
        page = r.text[:3_000_000]
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    page = re.sub(
        r"(?is)<(script|style|noscript|svg|nav|footer|header)\b.*?</\1>", " ", page
    )
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()
    name = (
        html.unescape(title.group(1)).strip()
        if title
        else urlparse(url).hostname or url
    )
    return name[:200], text


def save_page(url: str) -> str:
    url = url.strip()
    if not _public(url):
        return "I can't save that: only public web pages (http or https) can be saved."
    try:
        title, text = _fetch_page(url)
    except Exception as exc:
        return f"I can't save that page: {str(exc)[:120]}"
    if not text:
        return "I can't save that page: it had no readable text."
    doc = Document(
        doc_id="web:" + hashlib.sha1(url.encode()).hexdigest()[:16],
        source="web",
        doc_type="web_page",
        title=title,
        # the address is searchable too: "what did I save from example.org?"
        content=f"Saved from {url} ({urlparse(url).hostname})\n\n{text}",
        url=url,
    )
    with _lock, KnowledgeStore(DB_PATH) as store:
        IngestionPipeline(store, embedder=_embedder()).ingest([doc])
    return f'Saved "{title}" to your second brain.'


# -- background sync -------------------------------------------------------------------

_STARTED = {"on": False}


def start() -> None:
    """Sync shortly after Ultron starts, then every ULTRON_BRAIN_SYNC_MINUTES (5)."""
    if _STARTED["on"] or os.environ.get("ULTRON_SECOND_BRAIN") == "0":
        return
    _STARTED["on"] = True
    minutes = float(os.environ.get("ULTRON_BRAIN_SYNC_MINUTES", "5"))

    def loop() -> None:
        time.sleep(30)  # let Ultron finish starting first
        while True:
            t = time.time()
            try:
                counts = sync()
                logger.warning(
                    "Second brain synced in %.1fs: %s", time.time() - t, counts
                )
            except Exception:
                logger.exception("Second brain sync failed")
            time.sleep(max(60, minutes * 60))

    threading.Thread(target=loop, name="ultron-second-brain", daemon=True).start()
