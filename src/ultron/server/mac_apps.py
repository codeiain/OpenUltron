"""Read the user's email and calendar from the Mac's own Mail and Calendar apps.

Used on macOS when Gmail / a Google Calendar link aren't set up in cloud-keys.env
(``ULTRON_MAC_APPS=0`` turns it off). Read-only: nothing is marked as read, nothing is
changed. Mail is read through AppleScript; Calendar through EventKit (pyobjc).
macOS asks once for each ("Automation" for Mail, "Calendars" for Calendar), and the
prompt goes to whichever app started this server (Ultron.app normally).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

US, RS = "\x1f", "\x1e"  # unit / record separators in AppleScript output


class MacAppError(RuntimeError):
    """Mail or Calendar couldn't be read (often: permission not given yet)."""


def enabled() -> bool:
    return sys.platform == "darwin" and os.environ.get("ULTRON_MAC_APPS", "1") != "0"


def _osascript(script: str, timeout: float = 90) -> str:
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
    if r.returncode:
        raise MacAppError(r.stderr.strip() or f"osascript exited {r.returncode}")
    return r.stdout.rstrip("\n")


# -- Mail -----------------------------------------------------------------------------

# One search of the inbox (at most 100 unread looked at); the age in seconds avoids
# locale date formats.
_LIST = """
set US to character id 31
set RS to character id 30
set now to current date
tell application "Mail"
    set n to unread count of inbox
    if n is 0 then return "0"
    set unread to (messages of inbox whose read status is false)
    set k to count of unread
    if k > 100 then set k to 100
    set out to (n as text)
    repeat with i from 1 to k
        set m to item i of unread
        set age to ((date received of m) - now) as integer
        set out to out & RS & ((id of m) as text) & US & ((sender of m) as text) ¬
            & US & ((subject of m) as text) & US & (age as text)
    end repeat
end tell
return out
"""

_PREVIEWS = """
set US to character id 31
set RS to character id 30
set out to {}
tell application "Mail"
    repeat with theId in %s
        set m to first message of inbox whose id is (theId as integer)
        set c to content of m
        if (length of c) > 600 then set c to text 1 thru 600 of c
        set end of out to (theId as text) & US & c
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


def unread_mail(limit: int = 5) -> dict[str, Any]:
    """Latest unread messages in Mail's inboxes, newest first (Gmail's shape)."""
    limit = max(1, min(int(limit or 5), 10))
    try:
        listing = _osascript(_LIST)
        total, *rows = listing.split(RS)
        if not rows:
            return {"unread_total": 0, "messages": []}
        now = time.time()
        found = []
        for row in rows:
            parts = row.split(US)
            if len(parts) != 4:
                continue
            mid, sender, subject, age = parts
            try:
                at = now + int(age)
            except ValueError:
                at = now
            found.append((at, mid, sender, subject))
        found.sort(reverse=True)
        chosen = found[:limit]
        ids = "{" + ", ".join(mid for _, mid, _, _ in chosen) + "}"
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
            for at, mid, sender, subject in chosen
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
