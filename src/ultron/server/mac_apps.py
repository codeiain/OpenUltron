"""Read the user's email and calendar from the Mac's own Mail and Calendar apps.

Used on macOS when Gmail / a Google Calendar link aren't set up in cloud-keys.env
(``ULTRON_MAC_APPS=0`` turns it off). Read-only: nothing is marked as read, nothing is
changed. Mail is read through AppleScript; Calendar through EventKit (pyobjc).
macOS asks once for each ("Automation" for Mail, "Calendars" for Calendar), and the
prompt goes to whichever app started this server (Ultron.app normally).
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
US, RS = "\x1f", "\x1e"  # unit / record separators in AppleScript output


class MacAppError(RuntimeError):
    """Mail or Calendar couldn't be read (often: permission not given yet)."""


def enabled() -> bool:
    return sys.platform == "darwin" and os.environ.get("ULTRON_MAC_APPS", "1") != "0"


def _osascript(script: str, timeout: float = 90) -> str:
    t = time.time()
    try:
        r = subprocess.run(
            ["/usr/bin/osascript", "-"],
            input=script,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise MacAppError("Mail took too long to answer") from exc
    took = time.time() - t
    if took > 5:  # slow Mail is worth knowing about
        what = "previews" if "content of m" in script else "listing"
        steps = [x for x in r.stdout.split(RS) if x.startswith("T" + US)]
        logger.warning("Mail %s took %.1fs %s", what, took, steps)
    if r.returncode:
        raise MacAppError(r.stderr.strip() or f"osascript exited {r.returncode}")
    return r.stdout.rstrip("\n")


# -- Mail -----------------------------------------------------------------------------

# Fast: per account inbox, one bulk read of each property for its newest 60 messages
# (message 1 is the newest), instead of searching every message. Older unread mail is
# left out of the list; the unread total still counts it. The age in seconds avoids
# locale date formats.
_LIST = """
set US to character id 31
set RS to character id 30
set now to current date
tell application "Mail"
    set n to unread count of inbox
    if n is 0 then return "0"
    set out to (n as text)
    -- timing rows (3 fields, skipped by the parser; logged when Mail is slow)
    set took to ((current date) - now) as text
    set out to out & RS & "T" & US & "unread count" & US & took
    set boxes to mailboxes of inbox
    repeat with j from 1 to count of boxes
        set mb to item j of boxes
        set t0 to current date
        if (unread count of mb) > 0 then
            set k to count of messages of mb
            if k > 60 then set k to 60
            -- straight from the mailbox: one Apple event per property, not per message
            set rFlags to read status of (messages 1 thru k of mb)
            set rIds to id of (messages 1 thru k of mb)
            set rFroms to sender of (messages 1 thru k of mb)
            set rSubs to subject of (messages 1 thru k of mb)
            set rDates to date received of (messages 1 thru k of mb)
            repeat with i from 1 to k
                if not (item i of rFlags) then
                    set age to ((item i of rDates) - now) as integer
                    set loc to ((item i of rIds) as text) & "@" & j & "@" & i
                    set out to out & RS & loc & US ¬
                        & ((item i of rFroms) as text) & US ¬
                        & ((item i of rSubs) as text) & US & (age as text)
                end if
            end repeat
        end if
        set took to ((current date) - t0) as text
        set out to out & RS & "T" & US & (name of account of mb) & US & took
    end repeat
end tell
return out
"""

_PREVIEWS = """
set US to character id 31
set RS to character id 30
set out to {}
tell application "Mail"
    set boxes to mailboxes of inbox
    repeat with r in %s
        set mb to item (item 2 of r) of boxes
        set m to message (item 3 of r) of mb
        -- new mail may have shifted the positions: then look it up by id
        if (id of m) is not (item 1 of r) then
            set m to first message of mb whose id is (item 1 of r)
        end if
        set c to content of m
        if (length of c) > 600 then set c to text 1 thru 600 of c
        set end of out to ((item 1 of r) as text) & US & c
    end repeat
end tell
set AppleScript's text item delimiters to RS
return out as text
"""


def _mail_error(exc: MacAppError) -> RuntimeError:
    msg = str(exc)
    if "-1743" in msg or "Not authorized" in msg:
        return RuntimeError(
            "Ultron isn't allowed to read Mail yet: allow it in System Settings › "
            "Privacy & Security › Automation (Ultron › Mail)."
        )
    return RuntimeError(f"Couldn't read Mail: {msg[:200]}")


# -- Mail's own local index: instant, but needs Full Disk Access ---------------------

_INDEX_WARNED = {"done": False}
_COCOA_EPOCH = 978307200  # 2001-01-01, in case a Mail version stores dates that way


class _NoIndex(Exception):
    """Mail's index can't be used (not found, no Full Disk Access, unknown layout)."""


def _index_path() -> Path | None:
    """The newest ~/Library/Mail/V*/MailData/Envelope Index (ULTRON_MAIL_INDEX wins)."""
    env = os.environ.get("ULTRON_MAIL_INDEX")
    if env:
        return Path(env)
    mail = Path.home() / "Library" / "Mail"
    try:
        found = sorted(
            mail.glob("V*/MailData/Envelope Index"),
            key=lambda p: int(re.sub(r"\D", "", p.parts[-3]) or 0),
        )
    except OSError:  # no Full Disk Access: the folder itself can't be listed
        return mail / "V?" / "MailData" / "Envelope Index"
    return found[-1] if found else None


def _index_mail(limit: int) -> dict[str, Any]:
    path = _index_path()
    if path is None:
        raise _NoIndex("Mail's index wasn't found")
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error as exc:
        raise _NoIndex(f"can't open Mail's index ({exc}); Full Disk Access?") from exc
    try:
        cols = {
            t: {r[1] for r in db.execute(f"PRAGMA table_info({t})")}
            for t in ("messages", "mailboxes", "addresses", "subjects", "summaries")
        }
        need = {
            "ROWID",
            "sender",
            "subject",
            "date_received",
            "mailbox",
            "read",
            "deleted",
        }
        if not need <= cols["messages"] or "url" not in cols["mailboxes"]:
            raise _NoIndex("Mail's index has an unknown layout")
        has_summary = "summary" in cols["messages"] and "summary" in cols["summaries"]
        prefix = "m.subject_prefix" if "subject_prefix" in cols["messages"] else "''"
        where = (
            "FROM messages m JOIN mailboxes b ON b.ROWID = m.mailbox "
            "WHERE m.read = 0 AND m.deleted = 0 AND lower(b.url) LIKE '%/inbox'"
        )
        total = db.execute(f"SELECT count(*) {where}").fetchone()[0]
        rows = db.execute(
            f"SELECT a.address, a.comment, {prefix}, s.subject, "
            + ("su.summary, " if has_summary else "NULL, ")
            + "m.date_received "
            + where.replace(
                "WHERE",
                "LEFT JOIN addresses a ON a.ROWID = m.sender "
                "LEFT JOIN subjects s ON s.ROWID = m.subject "
                + (
                    "LEFT JOIN summaries su ON su.ROWID = m.summary "
                    if has_summary
                    else ""
                )
                + "WHERE",
            )
            + " ORDER BY m.date_received DESC LIMIT ?",
            (limit,),
        ).fetchall()
    except sqlite3.Error as exc:
        raise _NoIndex(f"can't read Mail's index ({exc}); Full Disk Access?") from exc
    finally:
        db.close()
    messages = []
    for address, name, pre, subject, summary, received in rows:
        at = float(received or 0)
        if at < 1104537600:  # before 2005: stored from 2001, not 1970
            at += _COCOA_EPOCH
        subject = f"{pre or ''}{subject or ''}".strip()
        messages.append(
            {
                "from": f"{name} <{address}>" if name else (address or "(unknown)"),
                "subject": subject or "(no subject)",
                "date": datetime.fromtimestamp(at)
                .astimezone()
                .strftime("%a %d %b %I:%M %p"),
                "preview": re.sub(r"\s+", " ", summary or "").strip()[:300],
            }
        )
    return {"unread_total": total, "messages": messages}


def unread_mail(limit: int = 5) -> dict[str, Any]:
    """Latest unread messages in Mail's inboxes, newest first (Gmail's shape).
    Mail's local index when Ultron has Full Disk Access (instant); else AppleScript."""
    limit = max(1, min(int(limit or 5), 10))
    try:
        return _index_mail(limit)
    except _NoIndex as why:
        if not _INDEX_WARNED["done"]:
            _INDEX_WARNED["done"] = True
            logger.warning("Mail index not used (%s); reading Mail the slow way", why)
    try:
        listing = _osascript(_LIST)
        timing = [r.split(US)[1:] for r in listing.split(RS) if r.startswith("T" + US)]
        if timing:
            logger.info("Mail listing steps (s): %s", timing)
        total, *rows = listing.split(RS)
        if not rows:
            return {"unread_total": 0, "messages": []}
        now = time.time()
        found = []
        for row in rows:
            parts = row.split(US)
            if len(parts) != 4:
                continue
            loc, sender, subject, age = parts
            mid, _, place = loc.partition("@")  # id@inbox number@position
            box, _, pos = place.partition("@")
            try:
                at = now + int(age)
            except ValueError:
                at = now
            found.append((at, mid, sender, subject, box or "1", pos or "1"))
        found.sort(reverse=True)
        chosen = found[:limit]
        ids = "{" + ", ".join(f"{{{m}, {b}, {p}}}" for _, m, _, _, b, p in chosen) + "}"
        previews = {}
        for item in _osascript(_PREVIEWS % ids).split(RS):
            mid, _, body = item.partition(US)
            previews[mid] = re.sub(r"\s+", " ", body).strip()[:300]
    except MacAppError as exc:
        raise _mail_error(exc) from exc
    return {
        "unread_total": int(total) if total.isdigit() else len(found),
        "messages": [
            {
                "from": sender,
                "subject": subject
                if subject and subject != "missing value"
                else "(no subject)",
                "date": datetime.fromtimestamp(at)
                .astimezone()
                .strftime("%a %d %b %I:%M %p"),
                "preview": previews.get(mid, ""),
            }
            for at, mid, sender, subject, _, _ in chosen
        ],
    }


# -- Calendar -------------------------------------------------------------------------


def _events(
    start: datetime, end: datetime
) -> list[tuple[str, float, bool, str | None]]:
    """(title, start timestamp, all day, location) for every calendar's events."""
    try:
        import EventKit
        from Foundation import NSDate
    except ImportError as exc:
        raise MacAppError("pyobjc-framework-EventKit isn't installed") from exc
    store = EventKit.EKEventStore.alloc().init()
    status = EventKit.EKEventStore.authorizationStatusForEntityType_(
        EventKit.EKEntityTypeEvent
    )
    full = getattr(EventKit, "EKAuthorizationStatusFullAccess", 3)
    if status != full:
        done, granted = threading.Event(), [False]

        def answered(ok, _err):
            granted[0] = bool(ok)
            done.set()

        if hasattr(store, "requestFullAccessToEventsWithCompletion_"):
            store.requestFullAccessToEventsWithCompletion_(answered)
        else:  # macOS 13 and older
            store.requestAccessToEntityType_completion_(
                EventKit.EKEntityTypeEvent, answered
            )
        done.wait(120)
        if not granted[0]:
            raise MacAppError("calendar access denied")
    pred = store.predicateForEventsWithStartDate_endDate_calendars_(
        NSDate.dateWithTimeIntervalSince1970_(start.timestamp()),
        NSDate.dateWithTimeIntervalSince1970_(end.timestamp()),
        None,
    )
    return [
        (
            str(ev.title() or "(no title)"),
            float(ev.startDate().timeIntervalSince1970()),
            bool(ev.isAllDay()),
            str(ev.location()) if ev.location() else None,
        )
        for ev in store.eventsMatchingPredicate_(pred) or []
    ]


def calendar_events(day: date, days: int = 1) -> list[dict[str, str]]:
    """Events from all of Calendar's calendars (the Google Calendar tool's shape)."""
    start = datetime.combine(day, datetime.min.time()).astimezone()
    end = start + timedelta(days=max(1, min(int(days or 1), 7)))
    try:
        found = _events(start, end)
    except MacAppError as exc:
        raise RuntimeError(
            "Ultron can't read your calendar yet: allow it in System Settings › "
            "Privacy & Security › Calendars."
            if "denied" in str(exc)
            else f"Couldn't read Calendar: {str(exc)[:200]}"
        ) from exc
    out = []
    for title, ts, all_day, location in sorted(found, key=lambda e: e[1]):
        when = datetime.fromtimestamp(ts).astimezone()
        out.append(
            {
                "title": title[:120],
                "when": f"{when:%a %d %b}" + ("" if all_day else f" {when:%I:%M %p}"),
                "location": (location or "")[:80],
            }
        )
    return out


# -- Reminders ------------------------------------------------------------------------
# Ultron's reminders also go to Apple Reminders (so they reach the phone and Watch),
# and the user's Reminders lists can be read, added to and ticked off. Never deletes.

_REMINDERS_DENIED = (
    "Ultron can't use Reminders yet: allow it in System Settings › "
    "Privacy & Security › Reminders."
)


def _reminder_store() -> Any:
    try:
        import EventKit
    except ImportError as exc:
        raise RuntimeError("pyobjc-framework-EventKit isn't installed") from exc
    store = EventKit.EKEventStore.alloc().init()
    kind = EventKit.EKEntityTypeReminder
    full = getattr(EventKit, "EKAuthorizationStatusFullAccess", 3)
    if EventKit.EKEventStore.authorizationStatusForEntityType_(kind) != full:
        done, granted = threading.Event(), [False]

        def answered(ok, _err):
            granted[0] = bool(ok)
            done.set()

        if hasattr(store, "requestFullAccessToRemindersWithCompletion_"):
            store.requestFullAccessToRemindersWithCompletion_(answered)
        else:  # macOS 13 and older
            store.requestAccessToEntityType_completion_(kind, answered)
        done.wait(120)
        if not granted[0]:
            raise RuntimeError(_REMINDERS_DENIED)
    return store


def _lists(store: Any) -> list[Any]:
    import EventKit

    return list(store.calendarsForEntityType_(EventKit.EKEntityTypeReminder) or [])


def _find_list(store: Any, name: str | None) -> Any:
    """The named list (case-insensitive, then by start), or the default list."""
    if not name:
        return store.defaultCalendarForNewReminders()
    lists = _lists(store)
    want = name.strip().lower()
    for match in (
        lambda t: t == want,
        lambda t: t.startswith(want) or want.startswith(t),
        lambda t: want in t,
    ):
        found = [c for c in lists if match(str(c.title()).lower())]
        if found:
            return found[0]
    names = ", ".join(str(c.title()) for c in lists)
    raise RuntimeError(f"No Reminders list called {name!r}. Lists: {names}")


def _incomplete(store: Any, lists: list[Any] | None) -> list[Any]:
    pred = store.predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(
        None, None, lists
    )
    done, found = threading.Event(), []

    def got(items):
        found.extend(items or [])
        done.set()

    store.fetchRemindersMatchingPredicate_completion_(pred, got)
    done.wait(30)
    return found


def _due(reminder: Any) -> tuple[str, float | None]:
    """(readable due date, timestamp) or ("", None) when it has none."""
    comps = reminder.dueDateComponents()
    if comps is None:
        return "", None
    from Foundation import NSCalendar

    when = NSCalendar.currentCalendar().dateFromComponents_(comps)
    if when is None:
        return "", None
    ts = when.timeIntervalSince1970()
    at = datetime.fromtimestamp(ts).astimezone()
    timed = comps.hour() not in (None, 0x7FFFFFFFFFFFFFFF)  # NSDateComponentUndefined
    return f"{at:%a %d %b}" + (f" {at:%I:%M %p}" if timed else ""), ts


def add_reminder(
    text: str, due: datetime | None = None, list_name: str | None = None
) -> str:
    """Add a reminder (with an alert at `due`, if given). Returns the list's name."""
    import EventKit
    from Foundation import NSCalendar, NSDate

    store = _reminder_store()
    target = _find_list(store, list_name)
    r = EventKit.EKReminder.reminderWithEventStore_(store)
    r.setTitle_(text[:200])
    r.setCalendar_(target)
    if due is not None:
        when = NSDate.dateWithTimeIntervalSince1970_(due.timestamp())
        units = 4 | 8 | 16 | 32 | 64  # year, month, day, hour, minute
        r.setDueDateComponents_(
            NSCalendar.currentCalendar().components_fromDate_(units, when)
        )
        r.addAlarm_(EventKit.EKAlarm.alarmWithAbsoluteDate_(when))
    ok, err = store.saveReminder_commit_error_(r, True, None)
    if not ok:
        raise RuntimeError(f"Couldn't save to Reminders: {err}")
    return str(target.title())


def list_reminders(list_name: str | None = None) -> list[dict[str, str]]:
    """Incomplete reminders: one list, or every list (soonest due first)."""
    store = _reminder_store()
    lists = [_find_list(store, list_name)] if list_name else None
    found = []
    for r in _incomplete(store, lists):
        due, ts = _due(r)
        found.append(
            (
                ts is None,  # dated first, soonest first; undated after
                ts or 0.0,
                {
                    "title": str(r.title() or "")[:200],
                    "list": str(r.calendar().title()),
                    "due": due,
                },
            )
        )
    return [item for _, _, item in sorted(found, key=lambda f: f[:2])][:50]


def complete_reminder(text: str) -> str:
    """Tick off the incomplete reminder whose title matches `text` (never deletes)."""
    store = _reminder_store()
    want = text.strip().lower()
    items = _incomplete(store, None)
    exact = [r for r in items if str(r.title()).strip().lower() == want]
    found = exact or [r for r in items if want and want in str(r.title()).lower()]
    if not found:
        return f"No open reminder matching {text!r}."
    if len(found) > 1:
        names = "; ".join(f"{r.title()} ({r.calendar().title()})" for r in found[:5])
        return f"Several match {text!r}: {names}. Which one?"
    r = found[0]
    r.setCompleted_(True)
    ok, err = store.saveReminder_commit_error_(r, True, None)
    if not ok:
        raise RuntimeError(f"Couldn't update Reminders: {err}")
    return f"Marked done in Reminders: {r.title()}"
