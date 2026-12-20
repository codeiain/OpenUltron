"""Ultron's second brain: notes, chats, remembered facts, saved pages and a
documents folder, kept in one searchable store on this Mac."""

import hashlib
import json
from datetime import datetime

import numpy as np
import pytest

from ultron.connectors._stubs import Document
from ultron.server import assistant_tools as at
from ultron.server import second_brain as sb
from ultron.server import ultron_brain as b


class FakeEmbedder:
    """Bag-of-words vectors: offline and deterministic."""

    model_version = "fake:1"
    dim = 64

    def is_available(self):
        return True

    def embed(self, text):
        v = np.zeros(self.dim, dtype=np.float32)
        for w in text.lower().split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % self.dim] += 1
        n = np.linalg.norm(v)
        return (v / n if n else v).tobytes()

    def embed_batch(self, texts):
        return [self.embed(t) for t in texts]


@pytest.fixture
def brain(tmp_path, monkeypatch):
    notes = {
        "n1": Document(
            doc_id="notes:n1",
            source="notes",
            doc_type="note",
            title="Leeds trip",
            content="Leeds trip: train at 9:40, hotel near the station, meeting Priya.",
            timestamp=datetime(2026, 12, 1),
        ),
        "n2": Document(
            doc_id="notes:n2",
            source="notes",
            doc_type="note",
            title="Pizza",
            content="Best pizza topping is mushroom and chilli.",
            timestamp=datetime(2026, 11, 2),
        ),
    }
    folder = tmp_path / "Ultron Brain"
    folder.mkdir()
    (folder / "boiler.md").write_text(
        "# Boiler\nThe boiler service is due in March 2027."
    )
    history = tmp_path / "history.jsonl"
    history.write_text(
        "\n".join(
            json.dumps(e)
            for e in [
                {
                    "id": "1",
                    "ts": 1797700000,
                    "role": "user",
                    "text": "how do I turn on vision mode",
                },
                {
                    "id": "2",
                    "ts": 1797700001,
                    "role": "ultron",
                    "text": "Click Vision mode in the HUD.",
                },
            ]
        )
    )
    monkeypatch.setattr(sb, "DB_PATH", tmp_path / "brain.db")
    monkeypatch.setattr(sb, "BRAIN_DIR", folder)
    monkeypatch.setattr(sb, "_history_path", lambda: history)
    monkeypatch.setattr(sb, "_embedder", lambda: FakeEmbedder())
    monkeypatch.setattr(sb, "notes_docs", lambda: list(notes.values()))
    monkeypatch.setattr(
        at, "memory_facts", lambda limit=200: ["My car is a blue Kia Niro"]
    )
    return notes


def _titles(hits):
    return [h["title"] for h in hits]


def test_sync_indexes_every_source(brain):
    counts = sb.sync()
    assert set(counts) >= {"notes", "ultron-chat", "memory", "files"}
    assert "Leeds trip" in _titles(sb.search("Leeds train hotel"))
    assert any("boiler" in h["snippet"].lower() for h in sb.search("boiler service"))
    assert any(h["source"] == "ultron-chat" for h in sb.search("vision mode HUD"))
    assert any("Kia" in h["snippet"] for h in sb.search("what car do I have"))


def test_resync_drops_deleted_notes(brain):
    sb.sync()
    del brain["n2"]
    sb.sync()
    assert "Pizza" not in _titles(sb.search("pizza topping"))


def test_save_page(brain, monkeypatch):
    monkeypatch.setattr(sb, "_public", lambda url: True)  # no DNS in tests
    monkeypatch.setattr(
        sb,
        "_fetch_page",
        lambda url: ("Sleep and memory", "Deep sleep helps the brain store memories."),
    )
    out = sb.save_page("https://example.org/sleep")
    assert "Sleep and memory" in out
    hit = sb.search("deep sleep memories")[0]
    assert hit["source"] == "web" and hit["url"] == "https://example.org/sleep"
    # found by the site too ("what did I save from example.org?")
    assert sb.search("example.org")[0]["source"] == "web"
    sb.sync()  # a sync never drops saved pages
    assert sb.search("deep sleep memories")


def test_save_page_refuses_local_addresses(brain):
    for url in (
        "http://127.0.0.1:8000/v1/ultron/history",
        "file:///etc/passwd",
        "ftp://x",
    ):
        assert "can't" in sb.save_page(url).lower()


def test_tools(brain, monkeypatch):
    sb.sync()
    out = at.run(
        "search_brain", {"query": "Leeds trip"}, "what's in my notes about Leeds"
    )
    assert out["untrusted"] and out["data"][0]["title"] == "Leeds trip"
    assert "asked" in at.run("save_page", {"url": "https://example.org"}, "hello")


@pytest.mark.parametrize(
    "said",
    [
        "what did I say about the boiler",
        "find my notes on the Leeds trip",
        "search my second brain for sleep",
        "what did you tell me about vision mode yesterday",
    ],
)
def test_brain_questions_go_to_claude(said):
    assert not b._chat_only(said)


def test_one_long_note_cannot_crowd_out_the_rest(brain):
    """A long note about servers split into many pieces once hid the one chat
    about MCP servers: at most two pieces per document come back."""
    brain["n3"] = Document(
        doc_id="notes:n3",
        source="notes",
        doc_type="note",
        title="discord server",
        content="\n\n".join(
            f"discord server setting {i}: " + "server " * 60 for i in range(30)
        ),
        timestamp=datetime(2026, 10, 1),
    )
    brain["n4"] = Document(
        doc_id="notes:n4",
        source="notes",
        doc_type="note",
        title="MCP",
        content="Looked at MCP servers that let an AI control a Mac.",
        timestamp=datetime(2026, 12, 20),
    )
    sb.sync()
    hits = sb.search("MCP servers")
    assert "MCP" in _titles(hits)[:2]
    assert _titles(hits).count("discord server") <= 2


def test_each_chat_exchange_is_its_own_entry(brain):
    sb.sync()
    hit = next(h for h in sb.search("vision mode HUD") if h["source"] == "ultron-chat")
    assert "vision mode" in hit["snippet"].lower() and "HUD" in hit["snippet"]
    assert "how do I turn on vision mode" in hit["title"]


def test_secrets_in_notes_are_scrubbed_from_results(brain):
    brain["n5"] = Document(
        doc_id="notes:n5",
        source="notes",
        doc_type="note",
        title="7Pace API token",
        content="7Pace API token: sk-live-4f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c",
        timestamp=datetime(2026, 9, 1),
    )
    sb.sync()
    hit = sb.search("7Pace API token")[0]
    assert "4f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c" not in hit["snippet"]
