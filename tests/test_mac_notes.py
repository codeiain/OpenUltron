"""Apple Notes on macOS: find, read, make and add to notes. Never deletes or
rewrites. Text goes to AppleScript as arguments, never pasted into the script."""

import pytest

from ultron.server import assistant_tools as at
from ultron.server import mac_apps, mac_notes

US, RS = "\x1f", "\x1e"


@pytest.fixture
def notes(monkeypatch):
    monkeypatch.setattr(mac_apps.sys, "platform", "darwin")
    monkeypatch.delenv("ULTRON_MAC_APPS", raising=False)
    calls = []

    def fake(script, args=(), timeout=45):
        calls.append((script, list(args)))
        return fake.reply

    fake.reply = ""
    monkeypatch.setattr(mac_notes, "_osascript", fake)
    return fake, calls


def test_find_by_title_then_body(notes):
    fake, calls = notes
    fake.reply = RS.join(
        [f"Packing list{US}Travel{US}Mon 01 Dec", f"Passport{US}Notes{US}Tue 02 Dec"]
    )
    out = mac_notes.find_notes("pa")
    assert out == [
        {"title": "Packing list", "folder": "Travel", "modified": "Mon 01 Dec"},
        {"title": "Passport", "folder": "Notes", "modified": "Tue 02 Dec"},
    ]
    script, args = calls[0]
    assert args == ["pa", ""]  # the query is an argument, not part of the script
    assert "on run argv" in script


def test_read_note_text_is_trimmed(notes):
    fake, calls = notes
    fake.reply = f"Packing list{US}Travel{US}" + "socks\n" * 2000
    out = mac_notes.read_note("Packing list")
    assert out["title"] == "Packing list" and out["folder"] == "Travel"
    assert out["text"].startswith("socks") and len(out["text"]) <= 4000
    assert calls[0][1] == ["Packing list"]


def test_read_missing_note(notes):
    fake, _ = notes
    fake.reply = ""
    assert "No note" in mac_notes.read_note("Nope")["error"]


def test_make_note_escapes_html(notes):
    fake, calls = notes
    fake.reply = "Notes"
    out = mac_notes.make_note("Ideas", "Buy <milk> & eggs\nCall Bob", None)
    assert out == "Made a note called Ideas in Notes."
    _, args = calls[0]
    assert args[0] == "Ideas"
    assert "&lt;milk&gt; &amp; eggs" in args[1] and "<br>" in args[1]
    assert args[2] == ""


def test_add_to_note(notes):
    fake, calls = notes
    fake.reply = "Shopping"
    assert mac_notes.add_to_note("shop", "bread") == "Added to Shopping."
    assert calls[0][1][0] == "shop" and "bread" in calls[0][1][1]
    assert "delete" not in calls[0][0].lower()


def test_add_to_missing_note(notes):
    fake, _ = notes
    fake.reply = ""
    assert "No note" in mac_notes.add_to_note("nope", "x")


def test_permission_error_explains(notes, monkeypatch):
    def denied(script, args=(), timeout=45):
        raise mac_apps.MacAppError(
            "Not authorized to send Apple events to Notes. (-1743)"
        )

    monkeypatch.setattr(mac_notes, "_osascript", denied)
    with pytest.raises(RuntimeError, match="Automation"):
        mac_notes.find_notes("x")


# -- the tools ------------------------------------------------------------------------


def test_tools_read_as_untrusted(notes, monkeypatch):
    monkeypatch.setattr(mac_notes, "read_note", lambda t: {"title": t, "text": "hi"})
    out = at.run("read_note", {"title": "Ideas"}, "what's in my ideas note")
    assert out["untrusted"] and out["data"]["text"] == "hi"


def test_writing_needs_asking(notes, monkeypatch):
    made = []
    monkeypatch.setattr(mac_notes, "make_note", lambda *a: made.append(a) or "ok")
    monkeypatch.setattr(mac_notes, "add_to_note", lambda *a: made.append(a) or "ok")
    assert "asked" in at.run(
        "make_note", {"title": "x", "text": "y"}, "what time is it"
    )
    assert "asked" in at.run("add_to_note", {"title": "x", "text": "y"}, "hello")
    assert made == []
    at.run("make_note", {"title": "Ideas", "text": "robots"}, "make a note: robots")
    at.run(
        "add_to_note",
        {"title": "Shopping", "text": "milk"},
        "add milk to my shopping note",
    )
    assert made == [("Ideas", "robots", None), ("Shopping", "milk")]


def test_no_words_lists_recent_notes(notes):
    """'Read my notes' asks with no words: list the most recently edited notes
    (AppleScript's `contains ""` matches nothing)."""
    fake, calls = notes
    fake.reply = RS.join(
        [f"Old{US}-900000", f"Newest{US}-60", f"Middle{US}-7200", f"Empty{US}x"]
    )
    out = mac_notes.find_notes("")
    assert [n["title"] for n in out] == ["Newest", "Middle", "Old", "Empty"]
    assert out[0]["modified"]  # readable
    assert "whose name contains" not in calls[0][0]  # every note, no search


def test_folder_with_no_words_lists_it(notes):
    fake, calls = notes
    fake.reply = f"A{US}-5"
    mac_notes.find_notes("", "Work")
    assert calls[0][1] == ["Work"] and "whose name contains" not in calls[0][0]


def test_read_note_is_shown_in_the_app(notes, monkeypatch):
    """The Mac app shows the note Ultron read in a viewer window (via events)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ultron.server.ultron_brain import ultron_router

    monkeypatch.setattr(
        mac_notes,
        "read_note",
        lambda t: {"title": "Shopping", "folder": "Notes", "text": "Wine\nMayo"},
    )
    at.run("read_note", {"title": "shopping"}, "read my shopping note")
    app = FastAPI()
    app.include_router(ultron_router)
    note = (
        TestClient(app, base_url="http://127.0.0.1")
        .get("/v1/ultron/events?client=desktop")
        .json()["note"]
    )
    assert note["title"] == "Shopping" and note["text"] == "Wine\nMayo"
    assert note["at"] > 0


def test_open_note_shows_it_in_notes_and_the_viewer(notes):
    fake, calls = notes
    fake.reply = f"Selected Time Travel{US}Notes{US}Paradoxes..."
    out = at.run("open_note", {"title": "time travel"}, "open my time travel note")
    script, args = calls[0]
    assert args == ["time travel"] and "show x" in script
    assert out["data"]["title"] == "Selected Time Travel"
    assert at.NOTE_VIEW["title"] == "Selected Time Travel" and at.NOTE_VIEW["at"] > 0


def test_open_missing_note(notes):
    fake, _ = notes
    fake.reply = ""
    out = at.run("open_note", {"title": "nope"}, "open my nope note")
    assert "No note" in out["data"]["error"]
