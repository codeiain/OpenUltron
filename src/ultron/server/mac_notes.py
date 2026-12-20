"""Apple Notes on macOS: find, read, make and add to notes, through AppleScript.

Never deletes a note or rewrites what's in one: writing is a new note or a line added
at the end. Everything the user (or the model) supplies goes to AppleScript as an
argument (``on run argv``), never pasted into the script, so note text can't break or
hijack it. macOS asks once for "Automation" (Ultron › Notes).
"""

from __future__ import annotations

import html
import subprocess
import time
from datetime import datetime
from typing import Any

from ultron.server.mac_apps import MacAppError

US, RS = "\x1f", "\x1e"
_READ_LIMIT = 4000

_HEAD = """
on run argv
    set US to character id 31
    set RS to character id 30
"""

_FIND = (
    _HEAD
    + """
    set q to item 1 of argv
    set f to item 2 of argv
    set out to {}
    tell application "Notes"
        if f is "" then
            set found to (notes whose name contains q)
            if (count of found) is 0 then
                set found to (notes whose plaintext contains q)
            end if
        else
            set found to (notes of (first folder whose name is f) whose name contains q)
        end if
        set n to count of found
        if n > 15 then set n to 15
        repeat with i from 1 to n
            set x to item i of found
            -- Notes won't hand over these inside a longer expression: get them first
            set nm to (get name of x)
            set fo to ""
            try
                set fo to (get name of (get container of x))
            end try
            set md to (get modification date of x) as text
            set end of out to nm & US & fo & US & md
        end repeat
    end tell
    set AppleScript's text item delimiters to RS
    return out as text
end run
"""
)

# No words: every note (or a folder's), names and ages in two bulk reads; the newest
# are picked in Python. AppleScript's `contains ""` matches nothing, so the search
# script can't do this. The age in seconds avoids locale date formats.
_RECENT = (
    _HEAD
    + """
    set f to item 1 of argv
    set now to current date
    tell application "Notes"
        if f is "" then
            set nms to name of notes
            set mds to modification date of notes
        else
            set fo to first folder whose name is f
            set nms to name of notes of fo
            set mds to modification date of notes of fo
        end if
    end tell
    set out to {}
    repeat with i from 1 to count of nms
        set age to ((item i of mds) - now) as integer
        set end of out to (item i of nms) & US & (age as text)
    end repeat
    set AppleScript's text item delimiters to RS
    return out as text
end run
"""
)

# Exact title first, then a title containing the words.
_PICK = """
    tell application "Notes"
        set found to (notes whose name is q)
        if (count of found) is 0 then set found to (notes whose name contains q)
        if (count of found) is 0 then return ""
        set x to item 1 of found
"""

_READ = (
    _HEAD
    + "    set q to item 1 of argv\n"
    + _PICK
    + """
        set nm to (get name of x)
        set fo to ""
        try
            set fo to (get name of (get container of x))
        end try
        set tx to (get plaintext of x)
        return nm & US & fo & US & tx
    end tell
end run
"""
)

# Same as reading, and the note is also opened in the Notes app.
_OPEN = _READ.replace(
    "        set tx to (get plaintext of x)",
    "        set tx to (get plaintext of x)\n        show x\n        activate",
)

_ADD = (
    _HEAD
    + "    set q to item 1 of argv\n    set b to item 2 of argv\n"
    + _PICK
    + """
        set old to (get body of x)
        set body of x to old & b
        return (get name of x)
    end tell
end run
"""
)

_MAKE = (
    _HEAD
    + """
    set b to item 2 of argv
    set f to item 3 of argv
    tell application "Notes"
        if f is "" then
            set target to default folder of default account
        else
            set target to first folder whose name is f
        end if
        make new note at target with properties {body:b}
        return (get name of target)
    end tell
end run
"""
)


def _osascript(script: str, args: tuple | list = (), timeout: float = 45) -> str:
    try:
        r = subprocess.run(
            ["/usr/bin/osascript", "-", *args],
            input=script,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise MacAppError("Notes took too long to answer") from exc
    if r.returncode:
        raise MacAppError(r.stderr.strip() or f"osascript exited {r.returncode}")
    return r.stdout.rstrip("\n")


def _run(script: str, *args: str) -> str:
    try:
        return _osascript(script, args)
    except MacAppError as exc:
        msg = str(exc)
        if "-1743" in msg or "Not authorized" in msg:
            raise RuntimeError(
                "Ultron isn't allowed to use Notes yet: allow it in System Settings › "
                "Privacy & Security › Automation (Ultron › Notes)."
            ) from exc
        if "-1719" in msg or "first folder" in msg:
            raise RuntimeError("There's no Notes folder with that name.") from exc
        raise RuntimeError(f"Couldn't use Notes: {msg[:200]}") from exc


def _html(text: str) -> str:
    return html.escape(text.strip()).replace("\n", "<br>")


def _recent(folder: str) -> list[dict[str, str]]:
    now = time.time()
    found = []
    for row in _run(_RECENT, folder).split(RS):
        name, _, age = row.partition(US)
        if not name:
            continue
        try:
            at: float | None = now + int(age)
        except ValueError:
            at = None
        found.append((at is not None, at or 0.0, name))
    found.sort(reverse=True)  # dated and newest first
    return [
        {
            "title": name,
            "folder": folder,
            "modified": datetime.fromtimestamp(at).strftime("%a %d %b") if ok else "",
        }
        for ok, at, name in found[:15]
    ]


def find_notes(query: str, folder: str | None = None) -> list[dict[str, str]]:
    """Notes whose title (else body) contains `query`, at most 15; with no words,
    the most recently edited notes (in `folder`, if given)."""
    if not query.strip():
        return _recent((folder or "").strip())
    out = _run(_FIND, query.strip(), (folder or "").strip())
    rows = [r.split(US) for r in out.split(RS) if r]
    return [
        {"title": r[0], "folder": r[1], "modified": r[2]} for r in rows if len(r) == 3
    ]


def read_note(title: str) -> dict[str, Any]:
    out = _run(_READ, title.strip())
    if not out:
        return {"error": f"No note called {title!r}."}
    name, folder, text = (out.split(US, 2) + ["", ""])[:3]
    return {"title": name, "folder": folder, "text": text.strip()[:_READ_LIMIT]}


def open_note(title: str) -> dict[str, Any]:
    """Open the note in the Notes app; returns its text, like read_note."""
    out = _run(_OPEN, title.strip())
    if not out:
        return {"error": f"No note called {title!r}."}
    name, folder, text = (out.split(US, 2) + ["", ""])[:3]
    return {"title": name, "folder": folder, "text": text.strip()[:_READ_LIMIT]}


def make_note(title: str, text: str, folder: str | None = None) -> str:
    body = f"<div><h1>{_html(title)}</h1></div><div>{_html(text)}</div>"
    where = _run(_MAKE, title.strip(), body, (folder or "").strip())
    return f"Made a note called {title.strip()} in {where}."


def add_to_note(title: str, text: str) -> str:
    name = _run(_ADD, title.strip(), f"<div>{_html(text)}</div>")
    return f"Added to {name}." if name else f"No note called {title!r}."


# Every note's id, title, age (seconds) and text, in four bulk reads: for the
# second brain's background sync.
_ALL = (
    _HEAD
    + """
    set now to current date
    tell application "Notes"
        set ids to id of notes
        set nms to name of notes
        set mds to modification date of notes
        set txs to plaintext of notes
    end tell
    set out to {}
    repeat with i from 1 to count of ids
        set age to ((item i of mds) - now) as integer
        set end of out to (item i of ids) & US & (item i of nms) & US ¬
            & (age as text) & US & (item i of txs)
    end repeat
    set AppleScript's text item delimiters to RS
    return out as text
end run
"""
)


def all_notes() -> list[dict[str, Any]]:
    """Every note: id, title, modified (datetime) and plain text."""
    now = time.time()
    notes = []
    for row in _run(_ALL).split(RS):
        parts = row.split(US, 3)
        if len(parts) != 4:
            continue
        nid, title, age, text = parts
        try:
            modified = datetime.fromtimestamp(now + int(age))
        except ValueError:
            modified = datetime.now()
        notes.append({"id": nid, "title": title, "modified": modified, "text": text})
    return notes
