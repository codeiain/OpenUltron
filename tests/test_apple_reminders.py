"""On macOS, Ultron's reminders also go to Apple Reminders (phone, Watch), and the
user's Reminders lists can be read, added to and ticked off."""

from datetime import datetime

import pytest

from ultron.server import assistant_tools as at
from ultron.server import mac_apps, ultron_safety


@pytest.fixture
def mac(monkeypatch, tmp_path):
    monkeypatch.setattr(ultron_safety, "DB_PATH", tmp_path / "ultron.db")
    monkeypatch.setattr(mac_apps.sys, "platform", "darwin")
    monkeypatch.delenv("ULTRON_MAC_APPS", raising=False)
    calls = []
    monkeypatch.setattr(
        mac_apps,
        "add_reminder",
        lambda text, due=None, list_name=None: (
            calls.append(("add", text, due, list_name)) or (list_name or "Reminders")
        ),
    )
    monkeypatch.setattr(
        mac_apps,
        "list_reminders",
        lambda list_name=None: (
            calls.append(("list", list_name))
            or [
                {"title": "Call Mom", "list": "Reminders", "due": "Sat 19 Dec 07:00 PM"}
            ]
        ),
    )
    monkeypatch.setattr(
        mac_apps,
        "complete_reminder",
        lambda text: calls.append(("done", text)) or f"Marked done: {text}",
    )
    return calls


def _spoken():
    with ultron_safety.db() as con:
        return con.execute("SELECT text FROM reminders WHERE done=0").fetchall()


def test_set_reminder_goes_to_both(mac):
    out = at.run(
        "set_reminder", {"text": "call Mom", "in_minutes": 30}, "remind me to call Mom"
    )
    assert _spoken() == [("call Mom",)]  # Ultron still says it when due
    kind, text, due, lst = mac[0]
    assert (kind, text, lst) == ("add", "call Mom", None)
    assert isinstance(due, datetime)
    assert "Apple Reminders" in out


def test_set_reminder_survives_apple_failure(mac, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("Ultron can't use Reminders yet")

    monkeypatch.setattr(mac_apps, "add_reminder", broken)
    out = at.run(
        "set_reminder", {"text": "stretch", "in_minutes": 5}, "remind me to stretch"
    )
    assert _spoken() == [("stretch",)]
    assert "can't use Reminders" in out


def test_list_reminders_reads_apple(mac):
    out = at.run("list_reminders", {}, "what are my reminders")
    assert out["untrusted"] and out["data"][0]["title"] == "Call Mom"
    assert mac == [("list", None)]


def test_read_a_named_list(mac):
    out = at.run("reminder_list", {"list": "Shopping"}, "what's on my shopping list")
    assert mac == [("list", "Shopping")] and out["data"]


def test_add_to_list_needs_asking(mac):
    assert "asked" in at.run(
        "add_to_list", {"item": "milk", "list": "Shopping"}, "hello"
    )
    assert mac == []
    at.run("add_to_list", {"item": "milk", "list": "Shopping"}, "add milk to shopping")
    assert mac == [("add", "milk", None, "Shopping")]


def test_complete_needs_asking(mac):
    assert "asked" in at.run("complete_reminder", {"text": "milk"}, "what's the time")
    assert mac == []
    out = at.run("complete_reminder", {"text": "milk"}, "mark milk as done")
    assert out == "Marked done: milk"


def test_cancel_also_ticks_off_apple(mac):
    at.run(
        "set_reminder", {"text": "call Mom", "in_minutes": 30}, "remind me to call Mom"
    )
    out = at.run(
        "cancel_reminder", {"id_or_text": "call Mom"}, "cancel the call Mom reminder"
    )
    assert _spoken() == []
    assert ("done", "call Mom") in mac
    assert "Cancelled 1" in out


def test_not_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(ultron_safety, "DB_PATH", tmp_path / "ultron.db")
    monkeypatch.setattr(mac_apps.sys, "platform", "win32")
    monkeypatch.setattr(
        mac_apps, "add_reminder", lambda *a, **k: pytest.fail("Mac only")
    )
    out = at.run("set_reminder", {"text": "x", "in_minutes": 5}, "remind me to x")
    assert "Apple" not in out
