"""Reading event pages that render in the browser (hackerearth.com/community/challenges/...).

Their HTML carries the event as a Next.js server-component payload: `self.__next_f.push([1,
"..."])` chunks that join into lines like `47:[...{"initialEventData": {...}}...]` and text rows
`58:T<hex length>,<text>`. The event record holds the title, organiser, start and end (UTC), team
size and contact; long fields ("$58") point at text rows. This turns that into plain page text,
dates written out in UTC, so the extraction can quote it like any other page.
Verified on live event pages 2026-12-23.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from kb_pipeline.sections import html_to_markdown

_PUSH_START = "self.__next_f.push(["
_PUSH = re.compile(r"self\.__next_f\.push\(\[\d+,(\".*\")\]\)", re.S)
_ROW_START = re.compile(rb"([0-9a-f]+):(?:T([0-9a-f]+),)?")
_REFERENCE = re.compile(r"\$[0-9a-f]+")
_EVENT_KEY = '"initialEventData":{'


def _payload(html: str) -> str:
    # One match per script, so a hostile page can't make the search quadratic.
    chunks = []
    for script in html.split("</script>"):
        start = script.find(_PUSH_START)
        if start >= 0 and (found := _PUSH.fullmatch(script, start)):
            chunks.append(found[1])
    return "".join(json.loads(chunk) for chunk in chunks)


def _text_rows(payload: str) -> dict[str, str]:
    """{"58": text}. Rows are `<id>:<json>\\n` or `<id>:T<hex byte length>,<text>`; a text row
    has no newline after it, so rows are read in order rather than searched for."""
    data = payload.encode()
    rows, position = {}, 0
    while position < len(data):
        match = _ROW_START.match(data, position)
        if match is None:  # not a row start: resume at the next line
            newline = data.find(b"\n", position)
            position = len(data) if newline < 0 else newline + 1
            continue
        if match.group(2) is None:  # a JSON row runs to the end of its line
            newline = data.find(b"\n", match.end())
            position = len(data) if newline < 0 else newline + 1
            continue
        start = match.end()
        end = start + int(match.group(2), 16)
        rows[match.group(1).decode()] = data[start:end].decode(errors="replace")
        position = end
    return rows


def _event(payload: str) -> dict | None:
    start = payload.find(_EVENT_KEY)
    if start < 0:
        return None
    try:
        event, _ = json.JSONDecoder().raw_decode(payload, start + len(_EVENT_KEY) - 1)
    except ValueError:
        return None
    return event if isinstance(event, dict) and event.get("title") else None


def _when(value: str | None) -> str | None:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return f"{moment.astimezone(UTC):%d %b %Y, %H:%M} UTC" if moment else None


def next_event_text(html: str) -> str | None:
    """The event page as text, or None when the page has no embedded event record."""
    if "self.__next_f" not in html:
        return None
    try:
        payload = _payload(html)
        event = _event(payload)
    except (ValueError, RecursionError):  # a malformed page is read as ordinary HTML
        return None
    if event is None:
        return None
    rows = _text_rows(payload)

    def resolve(value: object) -> str:
        text = str(value or "")
        if _REFERENCE.fullmatch(text):
            text = rows.get(text[1:], "")
        return html_to_markdown(text).strip() if "<" in text else text.strip()

    organisers = ", ".join(
        organiser["title"] for organiser in event.get("organizer") or [] if organiser.get("title")
    )
    lines = [f"# {event['title']}"]
    if organisers:
        lines.append(f"Organised by: {organisers}")
    if event.get("event_type"):
        lines.append(f"Event type: {event['event_type']}")
    if starts := _when(event.get("start_date")):
        lines.append(f"Starts: {starts}")
    if ends := _when(event.get("end_date")):
        lines.append(f"Ends: {ends}")
    if event.get("event_duration"):
        lines.append(f"Test duration: {event['event_duration']}")
    if event.get("is_team"):
        lines.append(f"Teams of {event.get('min_team_size')} to {event.get('max_team_size')}")
    else:
        lines.append("Individual participation (no teams)")
    if (event.get("event_poc") or {}).get("email"):
        lines.append(f"Contact: {event['event_poc']['email']}")
    for heading, field in (
        ("Announcements", "announcements"),
        ("About", "description_html"),
        ("Instructions", "instructions"),
        ("FAQ", "faq"),
    ):
        if text := resolve(event.get(field)):
            lines += ["", f"## {heading}", text]
    return "\n".join(lines)
