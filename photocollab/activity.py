"""Who visits PhotoCollab, for how long, and what they look at, for a page that only the owner sees.

An open page says every half minute that someone is there, but only while it is on the screen and somebody uses it. A visit
is all of that without a break of half an hour. `looks` has each photo once for each visit, so that going back and forth does
not count. Who signed in, and who changed something, is in `actions` already; see history.py.
"""
import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  started_at REAL NOT NULL, last_at REAL NOT NULL, seconds REAL NOT NULL DEFAULT 0); -- the time that somebody was really there
CREATE INDEX IF NOT EXISTS visits_user ON visits (user_id, started_at);
CREATE TABLE IF NOT EXISTS looks (
  visit_id INTEGER NOT NULL REFERENCES visits ON DELETE CASCADE, photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE,
  PRIMARY KEY (visit_id, photo_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS looks_photo ON looks (photo_id);
"""
BREAK = 30 * 60  # after this long, it is another visit
STEP = 75  # the page says it every 30 seconds, so after this long nobody was there for a while
SLOT = 1800  # times are added up by half hour, and the page makes days of them, as it knows where the owner is
TOP, RECENT = 6, 20

# What counts as a change, and what it is about. What a user suggests has its kind in the action.
SUGGESTED = {"date": "dates", "age": "dates", "person": "names", "location": "places", "description": "descriptions"}
CHANGES = {**dict.fromkeys(("name_face", "unname_face", "reject_name", "hide_face", "add_face", "remove_face"), "names"),
           **dict.fromkeys(("change_photos", "change_many", "delete_photos", "restore_photos", "erase_photos"), "photos"),
           **dict.fromkeys(("edit_person", "rename_person", "combine_people", "set_birth_date", "set_death_date", "set_family",
                            "set_details", "import_tree"), "people"),
           **dict.fromkeys(("add_album", "change_album", "delete_album"), "albums"),
           **dict.fromkeys(("add_event", "change_event", "delete_event"), "events")}
OF_PHOTOS = ["suggest", *(kind for kind, about in CHANGES.items() if about in ("names", "photos"))]


def here(con, user_id: int, photo_id: int | None = None) -> None:
    """The user is looking at PhotoCollab now, and at this photo."""
    now = time.time()
    visit = con.execute("SELECT id, last_at FROM visits WHERE user_id = ? ORDER BY started_at DESC LIMIT 1", (user_id,)).fetchone()
    if visit and now - visit["last_at"] <= BREAK:
        number, since = visit["id"], now - visit["last_at"]
        con.execute("UPDATE visits SET last_at = ?, seconds = seconds + ? WHERE id = ?", (now, since if 0 < since <= STEP else 0, number))
    else:
        number = con.execute("INSERT INTO visits (user_id, started_at, last_at) VALUES (?, ?, ?)", (user_id, now, now)).lastrowid
    if photo_id:
        con.execute("INSERT OR IGNORE INTO looks VALUES (?, ?)", (number, photo_id))


def summary(con, since: float = 0, user_id: int | None = None, owner_too: bool = False) -> dict:
    """What users did since then: all of them, with or without the owner, or only one."""
    from .profiles import SHOWN_NAME  # not above, because that needs the database, which needs the tables of this file
    people = {row["id"]: dict(row) for row in con.execute(
        f"SELECT id, username, first_name, picture, role, active, {SHOWN_NAME} AS name FROM users WHERE deleted IS NULL"
        " AND CASE WHEN ?1 IS NULL THEN ?2 OR role != 'owner' ELSE id = ?1 END ORDER BY name COLLATE NOCASE", (user_id, owner_too))}
    ids = json.dumps(list(people))
    whose = "user_id IN (SELECT value FROM json_each(?))"
    for one in people.values():
        one |= {"active": bool(one["active"]), "sign_ins": 0, "visits": 0, "seconds": 0, "longest": 0, "last_at": None, "here": False,
                "photos": 0, "comments": 0, "changes": 0}

    def fill(sql: str, *args) -> None:
        for row in con.execute(sql, args):
            people[row["user_id"]] |= {key: row[key] for key in row.keys() if key != "user_id"}

    fill(f"SELECT user_id, max(last_at) AS last_at, max(last_at) > ? AS here FROM visits WHERE {whose} GROUP BY user_id", time.time() - STEP, ids)
    fill("SELECT user_id, count(*) AS visits, sum(seconds) AS seconds, max(seconds) AS longest FROM visits"
         f" WHERE {whose} AND started_at >= ? GROUP BY user_id", ids, since)
    fill("SELECT user_id, count(DISTINCT photo_id) AS photos FROM visits JOIN looks ON visit_id = visits.id"
         f" WHERE {whose} AND started_at >= ? GROUP BY user_id", ids, since)
    fill(f"SELECT user_id, count(*) AS comments FROM comments WHERE {whose} AND created_at >= ? GROUP BY user_id", ids, since)
    fill(f"SELECT user_id, count(*) AS sign_ins FROM actions WHERE {whose} AND at >= ? AND kind = 'login' GROUP BY user_id", ids, since)
    about = {}
    for row in con.execute("SELECT user_id, kind, CASE kind WHEN 'suggest' THEN json_extract(target, '$.kind') END AS what, count(*) AS times"
                           f" FROM actions WHERE {whose} AND at >= ? GROUP BY user_id, kind, what", (ids, since)):
        if kind := SUGGESTED.get(row["what"]) if row["kind"] == "suggest" else CHANGES.get(row["kind"]):
            people[row["user_id"]]["changes"] += row["times"]
            about[kind] = about.get(kind, 0) + row["times"]

    def top(sql: str, *args) -> list[dict]:
        """The photos that `sql` has most often, with how many people that were. It gives `photo_id`, `user_id` and `what`."""
        return [dict(row) for row in con.execute(
            f"SELECT p.id, p.name, p.date_label, p.seconds, count(DISTINCT what) AS times, count(DISTINCT user_id) AS people FROM ({sql}) f"
            " JOIN photos p ON p.id = f.photo_id WHERE p.id NOT IN (SELECT photo_id FROM deleted)"
            f" GROUP BY p.id ORDER BY times DESC, people DESC, p.id LIMIT {TOP}", args)]

    looked = f"SELECT photo_id, user_id, visit_id AS what FROM visits JOIN looks ON visit_id = visits.id WHERE {whose} AND started_at >= ?"
    return {
        "people": list(people.values()), "about": about,
        "times": [list(row) for row in con.execute(
            f"SELECT CAST(started_at / {SLOT} AS INTEGER) * {SLOT} AS slot, sum(seconds), count(*) FROM visits"
            f" WHERE {whose} AND started_at >= ? GROUP BY slot ORDER BY slot", (ids, since))],
        "looked": top(looked, ids, since),
        "talked": top(f"SELECT photo_id, user_id, id AS what FROM comments WHERE {whose} AND created_at >= ? AND photo_id IS NOT NULL", ids, since),
        "changed": top("SELECT h.photo_id, a.user_id, a.id AS what FROM actions a JOIN history h ON h.action_id = a.id"
                       f" WHERE a.{whose} AND a.at >= ? AND h.photo_id IS NOT NULL AND a.kind IN (SELECT value FROM json_each(?))",
                       ids, since, json.dumps(OF_PHOTOS)),
        "faces": [dict(row) for row in con.execute(
            f"SELECT person_id AS id, count(*) AS times FROM ({looked}) JOIN photo_people USING (photo_id)"
            " WHERE photo_id NOT IN (SELECT photo_id FROM deleted) GROUP BY person_id ORDER BY times DESC, person_id LIMIT 8", (ids, since))],
        "recent": [dict(row) for row in con.execute(
            "SELECT user_id, started_at, seconds, (SELECT count(*) FROM looks WHERE visit_id = visits.id) AS photos FROM visits"
            f" WHERE {whose} AND started_at >= ? ORDER BY started_at DESC LIMIT {RECENT}", (ids, since))],
        "visits_since": con.execute("SELECT min(started_at) FROM visits").fetchone()[0],
        "actions_since": con.execute("SELECT min(at) FROM actions").fetchone()[0]}
