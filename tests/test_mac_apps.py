"""On macOS, check_email and calendar_events read Mail and Calendar when Gmail /
Google Calendar aren't set up."""

from datetime import date, datetime, timedelta

import pytest

from ultron.server import assistant_tools, mac_apps
from ultron.server import ultron_brain as b

US, RS = "\x1f", "\x1e"


def _listing(*rows):
    """What the Mail listing script prints: count, then id/sender/subject/age rows."""
    return f"{len(rows)}" + "".join(RS + US.join(map(str, r)) for r in rows)


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(mac_apps.sys, "platform", "darwin")
    monkeypatch.delenv("ULTRON_MAC_APPS", raising=False)
    monkeypatch.setattr(mac_apps, "_index_path", lambda: None, raising=False)
    for k in ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "GOOGLE_CALENDAR_ICS"):
        monkeypatch.delenv(k, raising=False)


def test_enabled_only_on_mac(monkeypatch, mac):
    assert mac_apps.enabled()
    monkeypatch.setenv("ULTRON_MAC_APPS", "0")
    assert not mac_apps.enabled()
    monkeypatch.delenv("ULTRON_MAC_APPS")
    monkeypatch.setattr(mac_apps.sys, "platform", "win32")
    assert not mac_apps.enabled()


def test_unread_mail_newest_first_with_previews(monkeypatch, mac):
    scripts = []

    def fake(script):
        scripts.append(script)
        if len(scripts) == 1:
            return _listing(
                ("11@1@9", "Old <old@x.com>", "Old news", -7200),
                ("12@2@1", "Boss <boss@x.com>", "Budget", -60),
                ("13@1@4", "Shop <s@x.com>", "missing value", -600),
            )
        return RS.join(
            [f"12{US}Please review the  budget\nby Friday.", f"13{US}Sale now on"]
        )

    monkeypatch.setattr(mac_apps, "_osascript", fake)
    out = mac_apps.unread_mail(2)
    assert out["unread_total"] == 3
    assert [m["subject"] for m in out["messages"]] == ["Budget", "(no subject)"]
    assert out["messages"][0]["from"] == "Boss <boss@x.com>"
    assert out["messages"][0]["preview"] == "Please review the budget by Friday."
    assert out["messages"][0]["date"]  # a readable time
    # only the chosen ones are opened, straight from their inbox and position
    assert "{{12, 2, 1}, {13, 1, 4}}" in scripts[1]
    assert "read status" not in scripts[1]  # reading never marks as read


def test_unread_mail_none(monkeypatch, mac):
    calls = []
    monkeypatch.setattr(mac_apps, "_osascript", lambda s: calls.append(s) or "0")
    assert mac_apps.unread_mail(5) == {"unread_total": 0, "messages": []}
    assert len(calls) == 1


def test_mail_permission_error_explains(monkeypatch, mac):
    def denied(script):
        raise mac_apps.MacAppError(
            "Not authorized to send Apple events to Mail. (-1743)"
        )

    monkeypatch.setattr(mac_apps, "_osascript", denied)
    with pytest.raises(RuntimeError, match="Automation"):
        mac_apps.unread_mail(5)


def test_calendar_events_format_and_order(monkeypatch, mac):
    base = datetime(2026, 12, 21, 9, 30).astimezone()
    monkeypatch.setattr(
        mac_apps,
        "_events",
        lambda start, end: [
            ("Standup", (base + timedelta(hours=1)).timestamp(), False, "Zoom"),
            ("Holiday", datetime(2026, 12, 21).timestamp(), True, None),
            ("Dentist", base.timestamp(), False, ""),
        ],
    )
    out = mac_apps.calendar_events(date(2026, 12, 21), 1)
    assert [e["title"] for e in out] == ["Holiday", "Dentist", "Standup"]
    assert out[0]["when"] == "Mon 21 Dec"
    assert out[1]["when"] == "Mon 21 Dec 09:30 AM"
    assert out[2]["location"] == "Zoom" and out[0]["location"] == ""


def test_calendar_permission_error_explains(monkeypatch, mac):
    def denied(start, end):
        raise mac_apps.MacAppError("calendar access denied")

    monkeypatch.setattr(mac_apps, "_events", denied)
    with pytest.raises(RuntimeError, match="Calendars"):
        mac_apps.calendar_events(date(2026, 12, 21), 1)


def test_check_email_uses_mail_without_gmail(monkeypatch, mac):
    monkeypatch.setattr(mac_apps, "unread_mail", lambda limit: {"from_mac": limit})
    assert b.check_email(3) == {"from_mac": 3}


def test_check_email_keeps_gmail_when_set_up(monkeypatch, mac):
    monkeypatch.setenv("GMAIL_ADDRESS", "a@b.c")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "pw")
    monkeypatch.setattr(mac_apps, "unread_mail", lambda limit: pytest.fail("used Mail"))

    class Boom(Exception):
        pass

    def no_imap(*a, **k):
        raise Boom

    monkeypatch.setattr(b.imaplib, "IMAP4_SSL", no_imap)
    with pytest.raises(Boom):
        b.check_email(3)


def test_calendar_uses_mac_without_ics(monkeypatch, mac):
    seen = {}
    monkeypatch.setattr(
        mac_apps,
        "calendar_events",
        lambda day, days: seen.update(day=day, days=days) or [{"title": "x"}],
    )
    assert assistant_tools.calendar_events("tomorrow", 2) == [{"title": "x"}]
    assert seen == {"day": date.today() + timedelta(days=1), "days": 2}


# -- Mail's local index (fast path, needs Full Disk Access) ---------------------------


def _index(tmp_path, rows):
    """A small Envelope Index like Mail's: messages + addresses/subjects/summaries."""
    import sqlite3

    db = tmp_path / "Envelope Index"
    c = sqlite3.connect(db)
    c.executescript(
        """
        CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT);
        CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
        CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
        CREATE TABLE summaries (ROWID INTEGER PRIMARY KEY, summary TEXT);
        CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, sender INTEGER,
            subject_prefix TEXT, subject INTEGER, summary INTEGER,
            date_received INTEGER, mailbox INTEGER, read INTEGER, deleted INTEGER);
        INSERT INTO mailboxes VALUES (1, 'ews://ABC/Inbox'),
            (2, 'imap://me@icloud.com/INBOX'), (3, 'ews://ABC/Sent%20Items');
        """
    )
    for i, (box, who, name, prefix, subj, summ, age, read, deleted) in enumerate(
        rows, 1
    ):
        c.execute("INSERT INTO addresses VALUES (?,?,?)", (i, who, name))
        c.execute("INSERT INTO subjects VALUES (?,?)", (i, subj))
        c.execute("INSERT INTO summaries VALUES (?,?)", (i, summ))
        c.execute(
            "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?)",
            (i, i, prefix, i, i, int(time.time()) - age, box, read, deleted),
        )
    c.commit()
    c.close()
    return db


import time  # noqa: E402


def test_mail_index_unread_inbox_newest_first(tmp_path, monkeypatch, mac):
    db = _index(
        tmp_path,
        [
            (
                1,
                "boss@x.com",
                "Boss",
                "Re: ",
                "Budget",
                "Please  review\nit.",
                60,
                0,
                0,
            ),
            (2, "a@icloud.com", "", "", "Photos", None, 600, 0, 0),
            (1, "old@x.com", "Old", "", "Read one", "x", 30, 1, 0),  # read
            (3, "me@x.com", "Me", "", "Sent", "x", 10, 0, 0),  # not an inbox
            (1, "gone@x.com", "Gone", "", "Deleted", "x", 5, 0, 1),  # deleted
            (2, "z@x.com", "Z", "", "Oldest", "x", 9000, 0, 0),
        ],
    )
    monkeypatch.setattr(mac_apps, "_index_path", lambda: db)
    monkeypatch.setattr(
        mac_apps, "_osascript", lambda s: pytest.fail("used AppleScript")
    )
    out = mac_apps.unread_mail(2)
    assert out["unread_total"] == 3
    assert [m["subject"] for m in out["messages"]] == ["Re: Budget", "Photos"]
    assert out["messages"][0]["from"] == "Boss <boss@x.com>"
    assert out["messages"][1]["from"] == "a@icloud.com"
    assert out["messages"][0]["preview"] == "Please review it."
    assert out["messages"][1]["preview"] == ""


def test_mail_falls_back_without_the_index(tmp_path, monkeypatch, mac):
    monkeypatch.setattr(mac_apps, "_index_path", lambda: tmp_path / "missing")
    monkeypatch.setattr(mac_apps, "_osascript", lambda s: "0")
    assert mac_apps.unread_mail(5) == {"unread_total": 0, "messages": []}


def test_mail_falls_back_on_unknown_layout(tmp_path, monkeypatch, mac):
    import sqlite3

    db = tmp_path / "Envelope Index"
    sqlite3.connect(db).execute(
        "CREATE TABLE messages (ROWID INTEGER)"
    ).connection.close()
    monkeypatch.setattr(mac_apps, "_index_path", lambda: db)
    monkeypatch.setattr(mac_apps, "_osascript", lambda s: "0")
    assert mac_apps.unread_mail(5)["unread_total"] == 0
