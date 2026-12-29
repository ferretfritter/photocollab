"""What users change waits for the owner, while they see it as done.

A user's change is kept in `suggestions` until the owner approves it, approves it with something else, or ignores it.
Only then is it saved and written into a file. Until then `show_own` lays the user's changes over what the database has,
for one connection that only reads. Every page then shows them by itself, because it asks for the same tables.
"""
import json
import time

from . import combine, dates, relatives, timeline
from .library import Library, Refused
from .profiles import SHOWN_NAME

# What users can do that waits for the owner, by the name of the function in main.py.
WAITS = {"suggest", "change_album", "delete_album", "edit_person", "set_birth_date", "set_death_date", "set_details", "set_family", "combine_people",
         "import_tree",
         "add_event", "change_event", "delete_event"}
# What they can do without that, and why. The owner decides on what is added here.
FREE = {"login": "their own account", "logout": "their own account", "change_password": "their own account",
        "change_profile": "their own account", "set_picture": "their own account", "remove_picture": "their own account",
        "forgot_password": "only asks for a link, which goes to the account's own email address or to the owner",
        "reset_password": "their own account, with a link that only they or the owner got",
        "add_album": "a new album is final at once, and only changing it later waits",
        "add_comment": "a comment never changes a photo, and the owner gets an alert", "edit_comment": "their own comment",
        "delete_comment": "their own comment",
        **dict.fromkeys(("start_chat", "send_message", "delete_message", "change_chat", "leave_chat"), "messages never change a photo"),
        "undo_action": "takes back what still waits; see undoing.py",
        "withdraw": "takes back what still waits", "withdraw_album": "takes back what still waits",
        "withdraw_person": "takes back what still waits", "withdraw_event": "takes back what still waits"}
ANSWER_SHOWN = 30 * 24 * 3600  # how long a user is told that the owner decided something else

NEW_PERSON = 900_000_000  # people who are only in a user's own changes get numbers from here on


def _copy(con, table: str, ids) -> None:
    """Put some rows of a table in a temporary one, and let that hide them from here on."""
    columns = ", ".join(f"{row['name']} {row['type']}{' COLLATE NOCASE' if row['name'] == 'name' and table != 'photos' else ''}"
                        for row in con.execute(f"PRAGMA main.table_info({table})"))
    con.execute(f"CREATE TEMP TABLE own_{table} ({columns})")
    if ids is not None:
        con.execute(f"INSERT INTO own_{table} SELECT * FROM main.{table} WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(list(ids)),))


def _lay_over(con, table: str, replaces: bool = True) -> None:
    hidden = f" WHERE id NOT IN (SELECT id FROM temp.own_{table})" if replaces else ""
    con.execute(f"CREATE TEMP VIEW {table} AS SELECT * FROM main.{table}{hidden} UNION ALL SELECT * FROM temp.own_{table}")


def show_own(con, user_id: int, others_like) -> None:
    """Let this connection see the user's own changes as if they were final. `others_like` gives the faces in other
    photos that get a name too when a face is named everywhere."""
    con.execute("PRAGMA temp_store = MEMORY")  # first, because it empties what is temporary
    _own_albums(con, user_id)
    timeline.show_own(con, user_id)
    waiting = con.execute("SELECT * FROM suggestions WHERE user_id = ? AND status = 'pending' AND kind IN ('date', 'location', 'description', 'person')"
                          " ORDER BY id", (user_id,)).fetchall()
    about = con.execute(ABOUT_PEOPLE + "user_id = ? ORDER BY id", (user_id,)).fetchall()
    if not waiting and not about:
        return
    plain = [row for row in waiting if row["kind"] != "person"]
    if plain:
        _copy(con, "photos", {row["photo_id"] for row in plain})
        for row in plain:
            value = json.loads(row["value"])
            if row["kind"] == "date":
                con.execute("UPDATE own_photos SET date = ?, date_label = ?, taken = ?, year = ? WHERE id = ?",
                            (*Library._date_columns(value), row["photo_id"]))
            elif row["kind"] == "description":
                con.execute("UPDATE own_photos SET description = ? WHERE id = ?", (value, row["photo_id"]))
            else:
                con.execute("UPDATE own_photos SET location = ?, location_label = ? WHERE id = ?", (*Library._location_columns(value), row["photo_id"]))
    people, tagged, named = {}, set(), {}  # names in lower case with their number, photos with people, and faces
    fresh = []

    def number(name, new):
        if name.lower() not in people:
            known = con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
            people[name.lower()] = known["id"] if known else new
            if not known:
                fresh.append((new, name))
        return people[name.lower()]

    for row in waiting:
        if row["kind"] != "person":
            continue
        name = json.loads(row["value"])
        person = number(name, NEW_PERSON + row["id"])
        tagged.add((row["photo_id"], person))
        face = row["face_id"] and con.execute("SELECT * FROM faces WHERE id = ? AND person_id IS NULL AND NOT hidden", (row["face_id"],)).fetchone()
        if face:
            named[face["id"]] = person
            for other in others_like(con, face, name) if row["everywhere"] else ():
                named.setdefault(other.ref, person)
                tagged.add((other.photo_id, person))
    tagged = [pair for pair in tagged if not con.execute("SELECT 1 FROM photo_people WHERE photo_id = ? AND person_id = ?", pair).fetchone()]
    changed, related = [], []
    for row in about:
        if row["kind"] == "combine":
            continue
        value, new = json.loads(row["value"]), NEW_PERSON * 2 + row["id"] * 2
        if row["kind"] != "family":
            changed.append((row["kind"], None if value is None else json.dumps(value, ensure_ascii=False) if row["kind"] != "description" else value,
                            number(row["person"], new)))
        elif value or all(con.execute("SELECT 1 FROM people WHERE name = ?", (row[key],)).fetchone() for key in ("person", "other")):
            related.append((number(row["person"], new), number(row["other"], new + 1), value))
    goes, taken = {}, []  # who is the same as whom, and in what order, with the dates to take over

    def now(person):
        while person in goes:
            person = goes[person]
        return person

    for row in about:  # last, so that everything else about someone who goes is about the one that stays too
        there = [people.get(row[key].lower()) or (known := con.execute("SELECT id FROM people WHERE name = ?", (row[key],)).fetchone())
                 and known["id"] for key in ("person", "other")] if row["kind"] == "combine" else ()
        if all(there) and there and now(there[0]) != now(there[1]):
            one, other = map(now, there)
            goes[one] = other
            taken.append((one, other, json.loads(row["value"])))
    if fresh or changed or goes:
        _copy(con, "people", {person for _, _, person in changed} | {person for pair in goes.items() for person in pair})
        con.executemany("INSERT INTO own_people (id, name, description, links) VALUES (?, ?, '', '[]')", fresh)
        for kind, value, person in changed:
            con.execute(f"UPDATE own_people SET {kind} = ? WHERE id = ?", (value, person))
        for one, other, take in taken:
            gone, keep = (con.execute("SELECT * FROM own_people WHERE id = ?", (i,)).fetchone() for i in (one, other))
            try:
                new = combine.facts(gone, keep, take)
            except (Refused, dates.BadDate):  # something else was changed since, and the owner will be told
                continue
            con.execute("UPDATE own_people SET born = ?, died = ?, description = ?, links = ? WHERE id = ?",
                        (new["born"], new["died"], new["description"], json.dumps(new["links"], ensure_ascii=False), other))
    if goes:
        con.execute("CREATE TEMP TABLE gone_people (id INTEGER PRIMARY KEY)")
        con.executemany("INSERT INTO gone_people VALUES (?)", [(person,) for person in goes])
        there, gone = {(photo, now(person)) for photo, person in tagged}, "person_id IN (SELECT id FROM temp.gone_people)"
        there |= {(row["photo_id"], now(row["person_id"])) for row in con.execute(f"SELECT * FROM photo_people WHERE {gone}")}
        tagged = [pair for pair in there if not con.execute("SELECT 1 FROM photo_people WHERE photo_id = ? AND person_id = ?", pair).fetchone()]
        named = {face: now(person) for face, person in named.items()} | {
            row["id"]: now(row["person_id"]) for row in con.execute(f"SELECT id, person_id FROM faces WHERE {gone}")}
    if related or goes:
        con.execute("CREATE TEMP TABLE own_family (person_id INTEGER, other_id INTEGER, kind TEXT, PRIMARY KEY (person_id, other_id))")
        con.execute("INSERT INTO own_family SELECT * FROM main.family")
        for one, other, kind in related:
            con.execute("DELETE FROM own_family WHERE person_id = ? AND other_id = ? OR other_id = ? AND person_id = ?", (one, other) * 2)
            if kind:
                con.execute("INSERT INTO own_family VALUES (?, ?, ?), (?, ?, ?)", (one, other, kind, other, one, relatives.BACK[kind]))
        for one, other in goes.items():
            relatives.join_family(con, one, other, "own_family")
        con.execute("CREATE TEMP VIEW family AS SELECT * FROM temp.own_family")
    if tagged:
        con.execute("CREATE TEMP TABLE own_photo_people (photo_id INTEGER, person_id INTEGER)")
        con.executemany("INSERT INTO own_photo_people VALUES (?, ?)", tagged)
    if named:
        _copy(con, "faces", named)
        con.executemany("UPDATE own_faces SET person_id = ? WHERE id = ?", [(person, face) for face, person in named.items()])
    # Only now, as everything above has to read what is final.
    for table, there in (("photos", plain), ("people", (fresh or changed) and not goes), ("faces", named)):
        if there:
            _lay_over(con, table)
    if goes:  # the copy keeps their rows, or those that are final would show again
        con.execute("CREATE TEMP VIEW people AS SELECT * FROM main.people WHERE id NOT IN (SELECT id FROM temp.own_people)"
                    " UNION ALL SELECT * FROM temp.own_people WHERE id NOT IN (SELECT id FROM temp.gone_people)")
        con.execute("CREATE TEMP VIEW photo_people AS SELECT * FROM main.photo_people WHERE person_id NOT IN (SELECT id FROM temp.gone_people)"
                    + " UNION ALL SELECT * FROM temp.own_photo_people" * bool(tagged))
    elif tagged:
        _lay_over(con, "photo_people", replaces=False)


# ---- people --------------------------------------------------------------

ABOUT_PEOPLE = "SELECT * FROM person_changes WHERE status = 'pending' AND "


def _same(row) -> tuple[str, list]:
    """SQL for the changes that are about the same thing as this one. A relationship can be entered at either person."""
    if row["kind"] not in ("family", "combine"):
        return "kind = ? AND person = ?", [row["kind"], row["person"]]
    return "kind = ? AND (person = ? AND other = ? OR other = ? AND person = ?)", [row["kind"], *[row["person"], row["other"]] * 2]


def _final(con, row):
    """What is saved now for what a change is about."""
    if row["kind"] == "family":
        found = con.execute("SELECT kind FROM family WHERE person_id = (SELECT id FROM people WHERE name = ?)"
                            " AND other_id = (SELECT id FROM people WHERE name = ?)", (row["person"], row["other"])).fetchone()
        return found["kind"] if found else None
    if row["kind"] == "combine":  # while it waits they are two people
        return None
    person = con.execute("SELECT * FROM people WHERE name = ?", (row["person"],)).fetchone()
    if row["kind"] == "description":
        return person["description"] if person else ""
    return json.loads((person and person[row["kind"]]) or ("[]" if row["kind"] == "links" else "null"))


def change_person(con, user_id: int, person: str, kind: str, value, other: str | None = None, import_id: int | None = None) -> None:
    """Keep what a user changed about a person, or brought in from a file. What puts something back as it is does not have to wait."""
    change = {"person": person, "kind": kind, "other": other}
    same, args = _same(change)
    con.execute(f"DELETE FROM person_changes WHERE status = 'pending' AND user_id = ? AND {same}", (user_id, *args))
    if value != _final(con, change):
        text = json.dumps(value, ensure_ascii=False)
        con.execute("INSERT INTO person_changes (user_id, person, kind, other, value, asked, created_at, import_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (user_id, person, kind, other, text, text, time.time(), import_id))


def _label(kind: str, value):
    return dates.label(value) if kind in ("born", "died") else value


def people(con, user_id: int, import_id: int | None = None) -> list[dict]:
    """What waits for the owner about people, with what is saved now. Everyone who may see family details sees this. What came
    from a file waits as a whole, so it is only given for that import."""
    return [{key: row[key] for key in ("id", "person", "kind", "other", "by")}
            | {"mine": row["user_id"] == user_id, "value": json.loads(row["value"]), "label": _label(row["kind"], json.loads(row["value"])),
               "now": _label(row["kind"], _final(con, row))}
            for row in con.execute(f"SELECT c.*, (SELECT {SHOWN_NAME} FROM users WHERE users.id = c.user_id) AS by"
                                   " FROM main.person_changes c WHERE status = 'pending' AND import_id IS ? ORDER BY kind != 'family' AND import_id IS NOT NULL, person, id", (import_id,))]


def people_answers(con, user_id: int) -> list[dict]:
    """What a user changed about people and the owner then decided otherwise, for a short note to them."""
    found = []
    for row in con.execute("SELECT * FROM person_changes WHERE user_id = ? AND answered_at > ? ORDER BY id", (user_id, time.time() - ANSWER_SHOWN)):
        same, args = _same(row)
        if row["kind"] == "combine" and row["status"] != "declined":
            continue
        asked, kept = json.loads(row["asked"]), _final(con, row)
        if asked != kept and not con.execute(f"SELECT 1 FROM person_changes WHERE user_id = ? AND id > ? AND {same}", (user_id, row["id"], *args)).fetchone():
            found.append({key: row[key] for key in ("person", "kind", "other")} | {"asked": _label(row["kind"], asked), "kept": _label(row["kind"], kept)})
    return found


def decide_person(con, row, approve: bool, value, clean_up: bool = True) -> None:
    """Save a change to a person, or something else in its place, or ignore it. Only one answer to the same question can be right.
    Two people are not combined here, because their photos have to follow; see `combine_people` in main.py."""
    now, known = time.time(), con.execute("SELECT * FROM people WHERE name = ?", (row["person"],)).fetchone()
    con.execute("UPDATE person_changes SET status = ?, value = ?, answered_at = ? WHERE id = ?",
                ("approved" if approve else "declined", json.dumps(value, ensure_ascii=False), now, row["id"]))
    if not approve or row["kind"] == "combine":
        return
    same, args = _same(row)
    con.execute(f"UPDATE person_changes SET status = 'declined', answered_at = ? WHERE status = 'pending' AND {same}", (now, *args))
    if row["kind"] == "family":
        if row["person"].lower() == row["other"].lower():
            raise Refused(f"{row['person']} cannot be their own relative.")
        relatives.set_one(con, row["person"], row["other"], value)
    elif not known:
        raise Refused(f"{row['person']} is not known yet. First approve who they are related to.")
    elif row["kind"] in ("born", "died"):
        life = {key: json.loads(known[key] or "null") for key in ("born", "died")} | {row["kind"]: value}
        dates.check_life(**life)
        con.execute(f"UPDATE people SET {row['kind']} = ? WHERE id = ?", (json.dumps(value) if value else None, known["id"]))
    else:
        now = {"description": known["description"], "links": json.loads(known["links"])} | {row["kind"]: value}
        Library.set_details(con, known["id"], **now)
    if clean_up:
        Library._drop_unused_people(con)


def renamed(con, old: str, name: str) -> None:
    """What waits about a person goes along when the owner gives them another name, or says that they are someone else."""
    for column in ("person", "other"):
        con.execute(f"UPDATE person_changes SET {column} = ? WHERE {column} = ? AND status = 'pending'", (name, old))
    con.execute("DELETE FROM person_changes WHERE status = 'pending' AND person = other")
    con.execute("UPDATE suggestions SET value = json_quote(?), asked = iif(asked IS NULL, NULL, json_quote(?)) WHERE kind = 'person'"
                " AND status = 'pending' AND json_extract(value, '$') = ? COLLATE NOCASE", (name, name, old))


# ---- albums --------------------------------------------------------------

TEXTS = ("name", "details")
WAITING = "SELECT * FROM album_changes WHERE status = 'pending' AND "


def _own_albums(con, user_id: int) -> None:
    waiting = con.execute(WAITING + "user_id = ? ORDER BY id", (user_id,)).fetchall()
    if not waiting:
        return
    gone = {row["album_id"] for row in waiting if row["kind"] == "delete"}
    _copy(con, "albums", {row["album_id"] for row in waiting})
    for kind in TEXTS:
        con.executemany(f"UPDATE own_albums SET {kind} = ? WHERE id = ?", [(row["value"], row["album_id"]) for row in waiting if row["kind"] == kind])
    con.execute("CREATE TEMP TABLE own_album_photos (album_id INTEGER, photo_id INTEGER, PRIMARY KEY (album_id, photo_id))")
    con.execute("INSERT INTO own_album_photos SELECT album_id, photo_id FROM main.album_photos WHERE album_id IN (SELECT id FROM own_albums)")
    for row in waiting:
        if row["kind"] == "add":
            con.execute("INSERT OR IGNORE INTO own_album_photos VALUES (?, ?)", (row["album_id"], row["photo_id"]))
        elif row["kind"] == "remove":
            con.execute("DELETE FROM own_album_photos WHERE album_id = ? AND photo_id = ?", (row["album_id"], row["photo_id"]))
    con.execute("CREATE TEMP VIEW album_photos AS SELECT * FROM main.album_photos WHERE album_id NOT IN (SELECT id FROM temp.own_albums)"
                " UNION ALL SELECT * FROM temp.own_album_photos")
    con.executemany("DELETE FROM own_album_photos WHERE album_id = ?", [(i,) for i in gone])
    # Its row has to stay in the copy, or the album itself would show again. So the view leaves it out.
    con.execute("CREATE TEMP TABLE gone_albums (id INTEGER PRIMARY KEY)")
    con.executemany("INSERT INTO gone_albums VALUES (?)", [(i,) for i in gone])
    con.execute("CREATE TEMP VIEW albums AS SELECT * FROM main.albums WHERE id NOT IN (SELECT id FROM temp.own_albums)"
                " UNION ALL SELECT * FROM temp.own_albums WHERE id NOT IN (SELECT id FROM temp.gone_albums)")


def change_album(con, album, user_id: int, texts: dict[str, str | None], add: list[int], remove: list[int]) -> None:
    """Keep what the maker changed in an album. What puts something back as it is does not have to wait."""
    def keep(kind, photo_id=None, value=None):
        con.execute("INSERT INTO album_changes (album_id, user_id, kind, photo_id, value, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (album["id"], user_id, kind, photo_id, value, time.time()))

    pending = "DELETE FROM album_changes WHERE album_id = ? AND status = 'pending' AND "
    for kind in TEXTS:
        now = con.execute(WAITING + "album_id = ? AND kind = ?", (album["id"], kind)).fetchone()
        if texts[kind] is not None and texts[kind] != (now["value"] if now else album[kind]):
            con.execute(pending + "kind = ?", (album["id"], kind))
            if texts[kind] != album[kind]:
                keep(kind, value=texts[kind])
    there = {row[0] for row in con.execute("SELECT photo_id FROM album_photos WHERE album_id = ?", (album["id"],))}
    waits = {(row["kind"], row["photo_id"]) for row in con.execute(WAITING + "album_id = ?", (album["id"],))}
    for kind, other, photos, final in (("add", "remove", add, lambda i: i in there), ("remove", "add", remove, lambda i: i not in there)):
        for photo_id in dict.fromkeys(photos):
            if (other, photo_id) in waits:
                con.execute(pending + "photo_id = ?", (album["id"], photo_id))
                waits.discard((other, photo_id))
            if not final(photo_id) and (kind, photo_id) not in waits:
                keep(kind, photo_id)
                waits.add((kind, photo_id))


def delete_album(con, album, user_id: int) -> None:
    if not con.execute(WAITING + "album_id = ? AND kind = 'delete'", (album["id"],)).fetchone():
        con.execute("INSERT INTO album_changes (album_id, user_id, kind, created_at) VALUES (?, ?, 'delete', ?)", (album["id"], user_id, time.time()))


def albums(con) -> list[dict]:
    """The changes to albums that wait for the owner, together for each album."""
    found = {}
    for row in con.execute(f"SELECT c.*, a.name, a.details, (SELECT {SHOWN_NAME} FROM users WHERE users.id = c.user_id) AS by FROM album_changes c"
                           " JOIN albums a ON a.id = album_id WHERE status = 'pending' AND (photo_id IS NULL OR photo_id NOT IN"
                           " (SELECT photo_id FROM deleted)) ORDER BY c.id"):
        album = found.setdefault(row["album_id"], {"id": row["album_id"], "name": row["name"], "details": row["details"], "by": row["by"],
                                                   "new_name": None, "new_details": None, "delete": None, "add": [], "remove": []})
        if row["kind"] in ("add", "remove"):
            album[row["kind"]].append({"id": row["id"], "photo": row["photo_id"]})
        else:
            album[f"new_{row['kind']}" if row["kind"] in TEXTS else "delete"] = {"id": row["id"], "value": row["value"]}
    return list(found.values())


def answer(con, album) -> str:
    """A short note to the maker when the owner decided otherwise than what they last changed."""
    last = con.execute("SELECT max(answered_at) FROM album_changes WHERE album_id = ?", (album["id"],)).fetchone()[0]
    if not last or last < time.time() - ANSWER_SHOWN or con.execute(WAITING + "album_id = ?", (album["id"],)).fetchone():
        return ""
    rows = con.execute("SELECT * FROM album_changes WHERE album_id = ? AND answered_at = ?", (album["id"], last)).fetchall()
    if all(row["status"] == "declined" for row in rows):
        return "The owner kept this album as it was."
    if any(row["status"] == "declined" for row in rows):
        return "The owner took over only some of your changes to this album."
    if any(row["kind"] in TEXTS and row["value"] != album[row["kind"]] for row in rows):
        return "The owner took over your changes to this album with other words."
    return ""


def said(con, album_id: int) -> str:
    """In words what waits for one album, for its maker."""
    kinds = [row["kind"] for row in con.execute(WAITING + "album_id = ?", (album_id,))]
    add, remove = kinds.count("add"), kinds.count("remove")
    return ", ".join(filter(None, ["the new name" * ("name" in kinds), "the details" * ("details" in kinds), f"{add} photo{'s' * (add > 1)} added" * bool(add), f"{remove} photo{'s' * (remove > 1)} taken out" * bool(remove)]))


def decide_album(con, album, approve: list[int], ignore: list[int], texts: dict[str, str | None]) -> None:
    rows = {row["id"]: row for row in con.execute(WAITING + "album_id = ?", (album["id"],))}
    if not set(approve + ignore) <= set(rows) or set(approve) & set(ignore):
        raise Refused("The changes to this album are different now. Look at them again.")
    now = time.time()
    con.executemany("UPDATE album_changes SET status = ?, answered_at = ? WHERE id = ?",
                    [("approved", now, i) for i in approve] + [("declined", now, i) for i in ignore])
    chosen = [rows[i] for i in approve]
    for row in chosen:
        value = row["value"] if texts.get(row["kind"]) is None else texts[row["kind"]]
        if row["kind"] == "name":
            if con.execute("SELECT 1 FROM albums WHERE name = ? AND user_id IS ? AND id != ?", (value, album["user_id"], album["id"])).fetchone():
                raise Refused(f"{value} is already the name of another album. Choose Modify to give this one a different name.")
            con.execute("UPDATE albums SET name = ? WHERE id = ?", (value, album["id"]))
        elif row["kind"] == "details":
            con.execute("UPDATE albums SET details = ? WHERE id = ?", (value, album["id"]))
        elif row["kind"] == "add":
            con.execute("INSERT OR IGNORE INTO album_photos VALUES (?, ?)", (album["id"], row["photo_id"]))
        elif row["kind"] == "remove":
            con.execute("DELETE FROM album_photos WHERE album_id = ? AND photo_id = ?", (album["id"], row["photo_id"]))
    if any(row["kind"] == "delete" for row in chosen):
        con.execute("DELETE FROM albums WHERE id = ?", (album["id"],))
