"""Events that people put together themselves: photos that belong together, with a name, and a date if they know it.

An event never changes a photo or its file. It only says that these photos are of the same moment, so that all events
together become a timeline. The groups that the app finds by itself are something else, see events.py.

What a user does with events waits for the owner in `event_changes`: one line for each user and event with everything they
changed in it. A new event has no number of its own until the owner approves it, so for its maker it gets one from NEW on.
"""
import json
import time
from datetime import date

from . import dates
from .library import Refused
from .profiles import SHOWN_NAME

NEW = 900_000_000
FIELDS = ("name", "details", "date")
ANSWER_SHOWN = 30 * 24 * 3600  # how long a user is told that the owner decided something else
COVERS = 5  # photos shown for an event on the timeline
WAITING = "SELECT * FROM main.event_changes WHERE status = 'pending' AND "


def _text(day: dict | None) -> str | None:
    return json.dumps(day) if day else None


def real(con, event_id: int) -> int:
    """The number of an event. The page of its maker may still use the one from before it was approved."""
    row = con.execute("SELECT event_id FROM event_changes WHERE id = ?", (event_id - NEW,)).fetchone() if event_id >= NEW else None
    return row["event_id"] if row and row["event_id"] else event_id


def _apply(con, event_id: int, value: dict) -> list[int]:
    """Put a change in an event. Gives the photos that were not in it yet."""
    if value.get("delete"):
        con.execute("DELETE FROM event_photos WHERE event_id = ?", (event_id,))
        con.execute("DELETE FROM events WHERE id = ?", (event_id,))
        return []
    for field in FIELDS:
        if field in value:
            con.execute(f"UPDATE events SET {field} = ? WHERE id = ?", (_text(value[field]) if field == "date" else value[field], event_id))
    added = [i for i in value.get("add", []) if con.execute(
        "INSERT OR IGNORE INTO event_photos SELECT ?, id FROM main.photos WHERE id = ?", (event_id, i)).rowcount > 0]
    con.executemany("DELETE FROM event_photos WHERE event_id = ? AND photo_id = ?", [(event_id, i) for i in value.get("remove", [])])
    return added


def add(con, user_id: int | None, value: dict) -> int:
    """Make an event at once. `user_id` is who made it, or None for the owner."""
    event_id = con.execute("INSERT INTO events (name, user_id, created_at) VALUES (?, ?, ?)", (value["name"], user_id, time.time())).lastrowid
    _apply(con, event_id, value)
    return event_id


def change(con, event_id: int, value: dict) -> list[int]:
    return _apply(con, event_id, value)


# ---- what users change ----------------------------------------------------

def show_own(con, user_id: int) -> None:
    """Let this connection see the user's own changes to events as if they were final."""
    waiting = con.execute(WAITING + "user_id = ? ORDER BY id", (user_id,)).fetchall()
    if not waiting:
        return
    con.execute("CREATE TEMP TABLE events (id INTEGER PRIMARY KEY, name TEXT, details TEXT, date TEXT, user_id INTEGER, created_at REAL)")
    con.execute("CREATE TEMP TABLE event_photos (event_id INTEGER, photo_id INTEGER, PRIMARY KEY (event_id, photo_id))")
    con.execute("INSERT INTO temp.events SELECT id, name, details, date, user_id, created_at FROM main.events")
    con.execute("INSERT INTO temp.event_photos SELECT event_id, photo_id FROM main.event_photos")
    for row in waiting:
        if not row["event_id"]:
            con.execute("INSERT INTO temp.events VALUES (?, '', '', NULL, ?, ?)", (NEW + row["id"], user_id, row["created_at"]))
        _apply(con, row["event_id"] or NEW + row["id"], json.loads(row["value"]))


def ask_new(con, user_id: int, value: dict) -> int:
    """Keep a new event of a user until the owner approves it."""
    return NEW + con.execute("INSERT INTO event_changes (user_id, value, created_at) VALUES (?, ?, ?)",
                             (user_id, json.dumps(value, ensure_ascii=False), time.time())).lastrowid


def waits(con, user_id: int, event_id: int):
    """What this user changed in an event and the owner has not answered."""
    by, number = ("id", event_id - NEW) if event_id >= NEW else ("event_id", event_id)
    return con.execute(WAITING + f"user_id = ? AND {by} = ?", (user_id, number)).fetchone()


def ask_change(con, user_id: int, event_id: int, new: dict) -> list[int]:
    """Keep what a user changed in an event. What puts something back as it is does not have to wait."""
    row = waits(con, user_id, event_id)
    value = json.loads(row["value"]) if row else {}
    if row and not row["event_id"]:  # it is not there yet, so this only changes what is asked
        there, value = set(), value | {field: new[field] for field in FIELDS if field in new}
    else:
        event = con.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        now = {"name": event["name"], "details": event["details"], "date": json.loads(event["date"] or "null")}
        there = {r[0] for r in con.execute("SELECT photo_id FROM event_photos WHERE event_id = ?", (event_id,))}
        for field in FIELDS:
            if field in new:
                value.pop(field, None)
                if new[field] != now[field]:
                    value[field] = new[field]
    before, plus, minus = set(value.get("add", [])), set(new.get("add", [])), set(new.get("remove", []))
    gone = set(value.get("remove", []))
    for key, photos in (("add", (before | plus) - minus - there), ("remove", ((gone | minus) - plus) & there)):
        value.pop(key, None)
        if photos:
            value[key] = sorted(photos)
    if row and not value:
        con.execute("DELETE FROM event_changes WHERE id = ?", (row["id"],))
    elif row:
        con.execute("UPDATE event_changes SET value = ? WHERE id = ?", (json.dumps(value, ensure_ascii=False), row["id"]))
    elif value:
        con.execute("INSERT INTO event_changes (event_id, user_id, value, created_at) VALUES (?, ?, ?, ?)",
                    (event_id, user_id, json.dumps(value, ensure_ascii=False), time.time()))
    return sorted(plus - (there - gone) - before)


def ask_delete(con, user_id: int, event_id: int) -> None:
    con.execute("DELETE FROM event_changes WHERE status = 'pending' AND user_id = ? AND (event_id = ? OR id = ?)", (user_id, event_id, event_id - NEW))
    if event_id < NEW:
        con.execute("INSERT INTO event_changes (event_id, user_id, value, created_at) VALUES (?, ?, '{\"delete\": true}', ?)",
                    (event_id, user_id, time.time()))


def _said(row) -> str:
    """In words what waits for one event, for the user who asked it."""
    value = json.loads(row["value"])
    if not row["event_id"]:
        return "this new event"
    add, remove = len(value.get("add", [])), len(value.get("remove", []))
    return ", ".join(filter(None, ["the new name" * ("name" in value), "the date" * ("date" in value), "the details" * ("details" in value),
                                   f"{add} photo{'s' * (add > 1)} added" * bool(add), f"{remove} photo{'s' * (remove > 1)} taken out" * bool(remove)]))


# ---- for the owner --------------------------------------------------------

def to_review(con) -> list[dict]:
    """What users changed in events, with what is saved now."""
    found = []
    there = {row[0] for row in con.execute("SELECT id FROM photos WHERE id NOT IN (SELECT photo_id FROM deleted)")}
    for row in con.execute(f"SELECT c.*, e.name, e.details, e.date, (SELECT {SHOWN_NAME} FROM users WHERE users.id = c.user_id) AS by"
                           " FROM event_changes c LEFT JOIN events e ON e.id = c.event_id WHERE status = 'pending' ORDER BY c.id"):
        value = json.loads(row["value"])
        found.append({"id": row["id"], "event": row["event_id"], "by": row["by"], "now": {
                          "name": row["name"], "details": row["details"], "date_label": dates.label(json.loads(row["date"] or "null"))},
                      "new": {field: value[field] for field in FIELDS if field in value} | ({"date_label": dates.label(value["date"])} if "date" in value else {}),
                      "delete": bool(value.get("delete")), **{key: [i for i in value.get(key, []) if i in there] for key in ("add", "remove")}})
    return found


def decide(con, row, approve: bool, other: dict, skip: list[int]) -> int | None:
    """Save what a user asked, with `other` texts or date and without the photos in `skip`, or ignore it. Gives the event."""
    if not approve:
        con.execute("UPDATE event_changes SET status = 'declined', answered_at = ? WHERE id = ?", (time.time(), row["id"]))
        return row["event_id"]
    value = json.loads(row["value"])
    value |= {field: new for field, new in other.items() if field in value or not row["event_id"]}
    for key in ("add", "remove"):
        if key in value:
            value[key] = [i for i in value[key] if i not in skip]
    if not row["event_id"] and not value.get("add"):
        raise Refused("Leave at least one photo in the event, or choose Ignore.")
    event_id = row["event_id"]
    if event_id:  # first, because deleting the event takes the change with it
        con.execute("UPDATE event_changes SET status = 'approved', saved = ?, answered_at = ? WHERE id = ?",
                    (json.dumps(value, ensure_ascii=False), time.time(), row["id"]))
        _apply(con, event_id, value)
    else:
        event_id = add(con, row["user_id"], value)
        con.execute("UPDATE event_changes SET status = 'approved', event_id = ?, saved = ?, answered_at = ? WHERE id = ?",
                    (event_id, json.dumps(value, ensure_ascii=False), time.time(), row["id"]))
    return event_id


def answers(con, user_id: int) -> list[str]:
    """Short notes to a user about what the owner decided otherwise, only for what they last changed in each event."""
    latest = {}
    for row in con.execute("SELECT c.*, e.name AS now FROM main.event_changes c LEFT JOIN main.events e ON e.id = event_id WHERE c.user_id = ? ORDER BY c.id", (user_id,)):
        latest[row["event_id"] or f"new {row['id']}"] = row
    found = []
    for row in latest.values():
        if row["status"] == "pending" or row["answered_at"] < time.time() - ANSWER_SHOWN:
            continue
        asked = json.loads(row["value"])
        if row["status"] == "declined":
            found.append(f"The owner kept {row['now']} as it was." if row["event_id"] else f"The owner did not take over your event {asked['name']}.")
        elif {key: part for key, part in json.loads(row["saved"]).items() if part} != {key: part for key, part in asked.items() if part}:
            found.append(f"The owner took over your changes to {row['now']}, but not exactly as you made them.")
    return found


# ---- showing them ----------------------------------------------------------

def shown_to(user: dict, where: str) -> str:
    """SQL for the events a user knows about: those with a photo they may see, and their own. `where` says which photos
    they may see, by `photo_id`. The owner sees all."""
    return "1" if user["role"] == "owner" else (
        f"(events.user_id = {int(user['id'])} OR events.id IN (SELECT event_id FROM event_photos WHERE {where}))")


def _when(days: list[dict]) -> tuple[date | None, str, int | None]:
    """When an event was by the dates of its photos: the first day, in words, and the year to show it under."""
    if not days:
        return None, "", None
    labels = {dates.label({**day, "t": None}) for day in days}
    first, last = min(days, key=lambda day: dates.span(day)[0]), max(day.get("to", day["y"]) for day in days)
    year, months = min(day["y"] for day in days), {(day["y"], day.get("m")) for day in days}
    if len(labels) > 1 and len(months) == 1 and first.get("m"):  # days in the same month
        labels = {dates.label({"k": "month", "y": year, "m": first["m"]})}
    return dates.span(first)[0], labels.pop() if len(labels) == 1 else str(year) if year == last else f"{year} to {last}", year


def listed(con, user: dict, where: str, args: list) -> list[dict]:
    """All events that a user knows about, the oldest first and those without any date last. Only the photos that they
    may see count, also for the date."""
    photos, own = {}, {}
    for row in con.execute(f"SELECT event_id, p.id, p.date FROM event_photos JOIN photos p ON p.id = photo_id WHERE {where}"
                           " ORDER BY p.taken IS NULL, p.taken, p.id", args):
        photos.setdefault(row["event_id"], []).append((row["id"], json.loads(row["date"]) if row["date"] else None))
    if user["role"] != "owner":
        own = {row["event_id"] or NEW + row["id"]: _said(row) for row in con.execute(WAITING + "user_id = ?", (user["id"],))}
    found = []
    for row in con.execute(f"SELECT events.*, (SELECT {SHOWN_NAME} FROM users WHERE users.id = events.user_id) AS by FROM events"):
        inside, mine = photos.get(row["id"], []), row["user_id"] == (None if user["role"] == "owner" else user["id"])
        if user["role"] != "owner" and not inside and not mine:
            continue
        day = json.loads(row["date"]) if row["date"] else None
        first, label, year = (dates.span(day)[0], dates.label(day), day["y"]) if day else _when([when for _, when in inside if when])
        step = max(1, len(inside) / COVERS)
        found.append({"id": row["id"], "name": row["name"], "details": row["details"], "date": day, "label": label, "year": year,
                      "count": len(inside), "undated": sum(not when for _, when in inside), "by": row["by"], "mine": mine,
                      "covers": [inside[int(at * step)][0] for at in range(min(COVERS, len(inside)))], "waiting": own.get(row["id"], ""),
                      "first": first})
    found.sort(key=lambda event: (event["first"] is None, event["first"] or date.max, event["name"].lower(), event["id"]))
    for event in found:
        del event["first"]
    return found


def of_photo(con, photo_id: int) -> list[dict]:
    """The events that a photo is in."""
    return [{"id": row["id"], "name": row["name"], "date": json.loads(row["date"]) if row["date"] else None,
             "date_label": dates.label(json.loads(row["date"] or "null"))} for row in con.execute(
        "SELECT events.* FROM events JOIN event_photos ON event_id = events.id WHERE photo_id = ? ORDER BY events.id", (photo_id,))]
