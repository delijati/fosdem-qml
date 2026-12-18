import datetime
import json
import math
import os
import types
import pyotherside
import xml.etree.ElementTree as ET

from urllib.parse import urljoin
from urllib.request import urlopen
from backend import db
from backend.config import FILENAME
from backend.utils import create_path, generate_fake_data
from backend.db import toggle, select_ids  # NOQA


__version__ = "1.2.0"

DOWNLOAD_TIMEOUT = 30


def text(elem, tag):
    """Text of a child element; "" when it is missing or empty."""
    return elem.findtext(tag) or ""


def parse_start(event, day, start):
    """Aware datetime from <date> (has the conference offset), else naive local."""
    date = text(event, "date")
    if date:
        return datetime.datetime.fromisoformat(date)
    return datetime.datetime.strptime(f"{day} {start}", "%Y-%m-%d %H:%M")


def is_running(event_data, now):
    """now must be timezone aware; naive events are compared in device time."""
    if event_data["datetime_start"].tzinfo is None:
        now = now.astimezone().replace(tzinfo=None)
    return event_data["datetime_start"] <= now <= event_data["datetime_end"]


def parse_event(event, day, room):
    """Row for db.EVENT_COLUMNS; None for events without start or duration."""
    start = text(event, "start")
    duration = text(event, "duration")

    if not start or not duration:
        return None

    hours, minutes = duration.split(":")[:2]
    duration_td = datetime.timedelta(hours=int(hours), minutes=int(minutes))

    datetime_start = parse_start(event, day, start)
    datetime_end = datetime_start + duration_td

    persons_elem = event.find("persons")
    persons = ""
    if persons_elem is not None:
        persons = ", ".join([p.text for p in persons_elem.findall("person") if p.text])

    return {
        "id": int(event.get("id")),
        "day": day,
        "start": start,
        "end": datetime_end.strftime("%H:%M"),
        "datetime_start": datetime_start.isoformat(),
        "datetime_end": datetime_end.isoformat(),
        "room": room,
        "title": text(event, "title"),
        "subtitle": text(event, "subtitle"),
        "track": text(event, "track"),
        "abstract": text(event, "abstract"),
        "description": text(event, "description"),
        "persons": persons,
        "url": text(event, "url"),
        "feedback_url": text(event, "feedback_url"),
        "type": text(event, "type"),
        "language": text(event, "language"),
    }


def parse_links(event):
    """(event_id, position, kind, title, href) for attachments and links."""
    event_id = int(event.get("id"))
    elems = [("attachment", e) for e in event.findall("./attachments/attachment")]
    elems += [("link", e) for e in event.findall("./links/link")]
    return [
        (event_id, position, kind, (elem.text or "").strip(), elem.get("href"))
        for position, (kind, elem) in enumerate(elems)
        if elem.get("href")
    ]


def parse_xml_schedule(path):
    """(meta, events, links) of a Pentabarf XML schedule."""
    tree = ET.parse(path)
    meta = {c.tag: c.text or "" for c in tree.findall("./conference/*")}
    events = []
    links = []
    for day_elem in tree.findall("./day"):
        day = day_elem.get("date")
        for room_elem in day_elem.findall("./room"):
            room = room_elem.get("name")
            for event in room_elem.findall("./event"):
                event_data = parse_event(event, day, room)
                if event_data is not None:
                    events.append(event_data)
                    links.extend(parse_links(event))
    return meta, events, links


def parse_json_event(event, day, room):
    """Row for db.EVENT_COLUMNS from a pretalx JSON event; None without start."""
    start = event.get("start") or ""
    duration = event.get("duration") or ""
    if not start or not duration:
        return None
    hours, minutes = duration.split(":")[:2]
    if event.get("date"):
        datetime_start = datetime.datetime.fromisoformat(event["date"])
    else:
        datetime_start = datetime.datetime.strptime(f"{day} {start}", "%Y-%m-%d %H:%M")
    datetime_end = datetime_start + datetime.timedelta(hours=int(hours), minutes=int(minutes))
    persons = ", ".join(
        p.get("public_name") or p.get("name") or "" for p in event.get("persons") or [])
    return {
        "id": int(event["id"]),
        "day": day,
        "start": start,
        "end": datetime_end.strftime("%H:%M"),
        "datetime_start": datetime_start.isoformat(),
        "datetime_end": datetime_end.isoformat(),
        "room": room,
        "title": event.get("title") or "",
        "subtitle": event.get("subtitle") or "",
        "track": event.get("track") or "",
        "abstract": event.get("abstract") or "",
        "description": event.get("description") or "",
        "persons": persons,
        "url": event.get("url") or "",
        "feedback_url": event.get("feedback_url") or "",
        "type": event.get("type") or "",
        "language": event.get("language") or "",
    }


def parse_json_schedule(path):
    """(meta, events, links) of a pretalx schedule.json (c3voc schema)."""
    with open(path, encoding="utf-8") as f:
        schedule = json.load(f)["schedule"]
    conference = schedule["conference"]
    base_url = schedule.get("base_url") or ""
    meta = {
        key: str(conference.get(key) or "")
        for key in ("acronym", "title", "start", "end", "time_zone_name")
    }
    meta["base_url"] = base_url
    # events name their room by "name"; the app shows "description" ("Janson")
    room_names = {
        r["name"]: r.get("description") or r["name"] for r in conference.get("rooms") or []}
    events = []
    links = []
    for day in conference.get("days") or []:
        for room_key, room_events in (day.get("rooms") or {}).items():
            for event in room_events:
                room = room_names.get(event.get("room") or room_key, room_key)
                event_data = parse_json_event(event, day["date"], room)
                if event_data is None:
                    continue
                events.append(event_data)
                items = [("attachment", a) for a in event.get("attachments") or []]
                items += [("link", link) for link in event.get("links") or []]
                links.extend(
                    (event_data["id"], position, kind, (item.get("title") or "").strip(),
                     urljoin(base_url, item["url"]))
                    for position, (kind, item) in enumerate(items)
                    if item.get("url"))
    return meta, events, links


def is_json_file(path):
    """True if the file starts with "{" (pretalx JSON), else XML is assumed."""
    with open(path, "rb") as f:
        return f.read(64).lstrip().startswith(b"{")


def import_schedule(stamp):
    # the schedule file keeps its old name; it holds XML or JSON
    if is_json_file(FILENAME):
        meta, events, links = parse_json_schedule(FILENAME)
    else:
        meta, events, links = parse_xml_schedule(FILENAME)
    meta["source_stamp"] = stamp
    db.replace_schedule(meta, events, links)


def ensure_imported():
    """Import schedule.xml into the database when it changed since the last import."""
    if not os.path.exists(FILENAME):
        return
    st = os.stat(FILENAME)
    stamp = "%d:%d" % (st.st_mtime_ns, st.st_size)
    if db.get_meta("source_stamp") != stamp:
        import_schedule(stamp)


def to_event(row):
    """Database row -> dict for QML."""
    row["datetime_start"] = datetime.datetime.fromisoformat(row["datetime_start"])
    row["datetime_end"] = datetime.datetime.fromisoformat(row["datetime_end"])
    row["lecture_checked"] = bool(row["lecture_checked"])
    row["removed"] = False
    return row


def removed_event(fav):
    """Event dict for a favorite that is no longer in the schedule."""
    event = {c: "" for c in db.EVENT_COLUMNS}
    event.update(fav)
    start = datetime.datetime.strptime(fav["day"] + " " + fav["start"], "%Y-%m-%d %H:%M")
    end = datetime.datetime.strptime(fav["day"] + " " + fav["end"], "%Y-%m-%d %H:%M")
    event["datetime_start"] = start
    event["datetime_end"] = end if end >= start else end + datetime.timedelta(days=1)
    event["lecture_checked"] = True
    event["removed"] = True
    return event


def select_events(*args, **kwargs):
    ensure_imported()
    return [to_event(r) for r in db.select_events(*args, **kwargs)]


def get_days():
    ensure_imported()
    return [{"date": d} for d in db.select_days()]


def find_tracks_by_day(day):
    ensure_imported()
    return [{"title": t} for t in db.select_tracks(day)]


def find_events_by_day_track(day, track):
    return select_events("e.day = ? AND e.track = ?", (day, track))


SEARCH_TEXT = "fold(e.title || ' ' || e.subtitle || ' ' || e.persons || ' ' || e.abstract)"


def search(query):
    """Talks of all days whose title, subtitle, speakers or abstract contain
    every word of query (case-insensitive)."""
    words = query.casefold().split()
    if not words:
        return []
    where = " AND ".join(["instr(%s, ?) > 0" % SEARCH_TEXT] * len(words))
    return select_events(where, words)


def get_current_lectures(show_only_marked=False, now=None):
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    events = select_events(favorites_only=show_only_marked)
    return [e for e in events if is_running(e, now)]


def get_links(event_id):
    """Links of a talk for its page: event page, attachments (slides), other
    links (video, chat, ...), feedback if not listed yet.

    Each is {"kind", "title", "href"}; kind "event" and "feedback" get their
    title in the UI.
    """
    ensure_imported()
    found = db.select_links(int(event_id))
    if found is None:
        return []
    url, feedback_url, links = found
    result = []
    if url:
        result.append({"kind": "event", "title": "Event page", "href": url})
    for kind, title, href in links:
        result.append({"kind": kind, "title": title or href, "href": href})
    if feedback_url and feedback_url not in {link["href"] for link in result}:
        result.append({"kind": "feedback", "title": "Feedback", "href": feedback_url})
    return result


def to_note(row):
    """Database row -> dict for QML; "day"/"time" of creation in device time."""
    created = datetime.datetime.fromisoformat(row["created_at"]).astimezone()
    row["day"] = created.strftime("%Y-%m-%d")
    row["time"] = created.strftime("%H:%M")
    row["event_id"] = row["event_id"] or 0
    return row


def save_note(note_id, text, event_id=0, now=None):
    """Create (note_id 0) or update a note; a blank text deletes it.

    event_id links a new note to a talk (0: no talk); the link of an existing
    note is kept. A talk has one note: new text for a talk that already has
    one is appended to it. Returns the note id, 0 if there is no note
    (anymore).
    """
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.isoformat()
    if not text.strip():
        if note_id:
            db.delete_note(note_id)
        return 0
    if note_id:
        db.update_note(note_id, text, stamp)
        return note_id
    talk = None
    if event_id:
        found = select_events("e.id = ?", (int(event_id),))
        talk = found[0] if found else None
    if talk:
        existing = db.select_notes(talk["id"])
        if existing:
            note = existing[0]
            db.update_note(note["id"], note["text"].rstrip() + "\n" + text, stamp)
            return note["id"]
    return db.insert_note(text, stamp, talk)


def delete_note(note_id):
    db.delete_note(note_id)


def list_notes():
    """All notes, newest first."""
    return [to_note(r) for r in db.select_notes()]


def notes_for_event(event_id):
    return [to_note(r) for r in db.select_notes(int(event_id))]


def minutes_until(when, now):
    """Whole minutes from now until when, rounded up (naive = device time)."""
    if when.tzinfo is None:
        now = now.astimezone().replace(tzinfo=None)
    return math.ceil((when - now).total_seconds() / 60)


def get_now_and_next(show_only_marked=False, now=None, window_min=60):
    """Running talks ("group": "now", "minutes" until the end) and talks
    starting within window_min ("group": "next", "minutes" until the start),
    each group sorted by "minutes"."""
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    running = []
    upcoming = []
    for event in select_events(favorites_only=show_only_marked):
        if is_running(event, now):
            event["group"] = "now"
            event["minutes"] = minutes_until(event["datetime_end"], now)
            running.append(event)
        else:
            starts_in = minutes_until(event["datetime_start"], now)
            if 0 < starts_in <= window_min:
                event["group"] = "next"
                event["minutes"] = starts_in
                upcoming.append(event)
    key = lambda e: (e["minutes"], e["id"])  # noqa: E731
    return sorted(running, key=key) + sorted(upcoming, key=key)


def select_all():
    """Favorites with the data of the current schedule, ordered by start.

    Favorites whose talk was removed from the schedule are kept with
    "removed": True and the data from when they were marked.
    "clash_titles" lists the other favorites running at the same time
    (", " separated, "" if none; removed talks never clash).
    """
    events = select_events(favorites_only=True)
    for event in events:
        event["clash_titles"] = ", ".join(
            other["title"] for other in events
            if other is not event
            and other["datetime_start"] < event["datetime_end"]
            and event["datetime_start"] < other["datetime_end"]
        )
    removed = [removed_event(f) for f in db.select_removed_favorites()]
    for event in removed:
        event["clash_titles"] = ""
    return sorted(events + removed, key=lambda e: (e["datetime_start"].replace(tzinfo=None), e["id"]))


# Favorites set by the "fake" schedule so the agenda shows days and overlaps:
# 1002/1003 and 4001/4002 overlap, 1001 and 4004 do not.
FAKE_FAVORITES = [1001, 1002, 1003, 4001, 4002, 4004]


def mark_fake_favorites():
    ensure_imported()
    marked = set(db.select_ids())
    for event in select_events():
        if event["id"] in FAKE_FAVORITES and event["id"] not in marked:
            db.insert(types.SimpleNamespace(**event))


def check_schedule(path):
    """Error message if path is not a usable schedule (Pentabarf XML or
    pretalx JSON), else ""."""
    if is_json_file(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except ValueError as e:
            return "invalid JSON (%s)" % e
        conference = (data.get("schedule") or {}).get("conference") or {}
        if not isinstance(conference.get("days"), list):
            return "not a pretalx schedule"
        return ""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        return "invalid XML (%s)" % e
    if root.tag != "schedule" or root.find("day") is None:
        return "not a Pentabarf schedule"
    return ""


def fetch(url, target):
    with urlopen(url, timeout=DOWNLOAD_TIMEOUT) as response, open(target, "wb") as f:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                pyotherside.send("on-progress", min(99, done * 100 // total))


def fosdem_year(today=None):
    """Year of the next FOSDEM: from September on, the schedule of next
    February is the one to download."""
    today = today or datetime.date.today()
    return today.year + 1 if today.month >= 9 else today.year


def default_schedule_urls(year=None):
    """FOSDEM schedule URLs to try in order: pretalx JSON, then Pentabarf XML."""
    year = year or fosdem_year()
    return [
        "https://pretalx.fosdem.org/fosdem-%d/p/schedule.json" % year,
        "https://fosdem.org/%d/schedule/xml" % year,
    ]


def download_one(url, part):
    """Download url into part; error message or ""."""
    try:
        fetch(url, part)
        return check_schedule(part)
    except (OSError, ValueError) as e:
        return str(getattr(e, "reason", None) or e)


def download_file(url, fallback_url=""):
    """Download into a temp file and replace the schedule only if it is valid.

    If url fails and fallback_url is given, fallback_url is tried.
    Returns "" on success, else a short error message; the old schedule stays.
    """
    create_path(FILENAME)

    if url.lower() == "fake" or url.lower() == "test":
        generate_fake_data()
        mark_fake_favorites()
        return ""

    part = FILENAME + ".part"
    error = download_one(url, part)
    if error and fallback_url:
        fallback_error = download_one(fallback_url, part)
        error = "" if not fallback_error else "%s; %s" % (error, fallback_error)

    if error:
        if os.path.exists(part):
            os.remove(part)
        return error

    os.replace(part, FILENAME)
    ensure_imported()
    pyotherside.send("on-progress", 100)
    return ""


def file_exists():
    return os.path.exists(FILENAME)
