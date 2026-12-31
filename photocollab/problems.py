"""What exactly went wrong with a file, so that the owner can see it without the container log.

The tables of the jobs say which files have a problem. `errors` has the time and the error itself for each of those, and
also the problems that no job keeps a record of. Its lines are thrown away when the files are tried again.
"""
import time
import traceback

SCHEMA = """
CREATE TABLE IF NOT EXISTS errors (
  kind TEXT NOT NULL, ref TEXT NOT NULL, photo_id INTEGER REFERENCES photos ON DELETE CASCADE,
  at REAL NOT NULL, why TEXT NOT NULL, details TEXT NOT NULL, PRIMARY KEY (kind, ref)) WITHOUT ROWID;
"""
LONGEST = 4000  # how much of an error is kept

KINDS = {"copy": "Not copied", "import": "Not moved in from the import folder", "look": "Not looked at", "folder": "Folder not opened",
         "read": "Date, place and people in the file not read", "picture": "Could not be shown", "play": "Not ready to play",
         "faces": "Not searched for faces", "contents": "Not included in search by what photos show",
         "write": "Details not written into the file", "task": "Not changed", "change": "Not changed"}

AGAIN = "PhotoCollab tries again when you press Try again, and each time it starts."
# Signs in an error, what they mean, and what the owner can do about it.
SIGNS = (
    ("cannot identify image", "The file is damaged or is not really a photo.",
     "Open the original on your computer. If it does not open there either, replace it with a good copy. " + AGAIN),
    ("cannot identify video", "The file is damaged or is not really a video.",
     "Open the original on your computer. If it does not play there either, replace it with a good copy. " + AGAIN),
    ("cannot read the pictures", "The video is damaged, or was recorded in a way that PhotoCollab does not know.",
     "Open the original on your computer. If it plays there, save it again as an MP4 with H.264 and use that copy. " + AGAIN),
    ("truncated", "The file is damaged: its end is missing.",
     "It was probably not copied completely. Copy the original to the photo folder again. " + AGAIN),
    ("broken data stream", "The file is damaged.", "Replace the original with a good copy. " + AGAIN),
    ("decompression bomb", "The photo has too many pixels to open safely.", "Make a smaller copy of the photo and put that in the photo folder."),
    ("codec can't encode", "The name of the file has characters that cannot be read.", "Give the original another name."),
    ("[Errno 2]", "The file is missing.",
     "Check that the file is still there and that the folder is connected to the app. " + AGAIN),
    ("[Errno 5]", "The disk could not read or write the file.", "Check the health of the disk on your server."),
    ("[Errno 13]", "PhotoCollab is not allowed to read the file.",
     "Give the user that PhotoCollab runs as permission to read the photo folder and everything in it. " + AGAIN),
    ("[Errno 28]", "The disk is full.", "Make room on the disk that has the app's data. " + AGAIN),
    ("disk is full", "The disk is full.", "Make room on the disk that has the app's data. " + AGAIN),
    ("[Errno 30]", "PhotoCollab cannot write there, because the disk is read-only.", "Check the folder of the app's data in the settings of the app on your server."),
    ("[Errno 122]", "The space that PhotoCollab may use is full.", "Raise the quota of the app's data on your server. " + AGAIN),
    ("timed out after", "It took too long, so PhotoCollab gave up.", "The server may have been busy. " + AGAIN))


def _chain(error: BaseException) -> list[BaseException]:
    """The error and those that caused it, the first cause last."""
    found = []
    while error and error not in found:
        found.append(error)
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return found


def _sign(text: str) -> tuple[str, str] | None:
    return next(((why, tip) for sign, why, tip in SIGNS if sign in text), None)


def cause(error: BaseException) -> str:
    """What an error comes down to in plain words, without names of folders, or nothing if it is not a known one."""
    return next((known[0] for one in _chain(error) if (known := _sign(str(one)))), "")


def why(problem: str) -> str:
    """An error in words that help the owner."""
    known = _sign(problem)
    return known[0] if known else problem


def tip(details: str) -> str:
    """What the owner can do about it, if that is known."""
    known = _sign(details)
    return known[1] if known else ""


def explain(error: BaseException) -> str:
    """The same for an error. If it says itself what could not be done, the cause is added."""
    text, known = str(error)[:500] or type(error).__name__, cause(error)
    return f"{text} {known}" if known and error.__cause__ and not _sign(text) else known or text


def technical(error: BaseException, trace: bool = False) -> str:
    """The error itself, with what caused it. With `trace` also where in the program it happened."""
    if trace:
        text = "".join(traceback.format_exception(error)).strip()[-LONGEST:]
    else:
        text = "\nCaused by ".join(f"{type(one).__name__}: {one}" for one in _chain(error))[:LONGEST]
    return text.encode("utf-8", "backslashreplace").decode()  # names of files can have characters that cannot be stored


def keep(con, kind: str, ref: str | int, error: BaseException, photo_id: int | None = None) -> None:
    """Remember what went wrong. For photos, `ref` is their number and `photo_id` too."""
    ref = str(ref).encode("utf-8", "backslashreplace").decode()
    con.execute("INSERT OR REPLACE INTO errors (kind, ref, photo_id, at, why, details) VALUES (?, ?, ?, ?, ?, ?)",
                (kind, ref, photo_id, time.time(), explain(error).encode("utf-8", "backslashreplace").decode(), technical(error)))


def clear(con, *kinds: str) -> None:
    con.execute(f"DELETE FROM errors WHERE kind IN ({', '.join('?' * len(kinds))})", kinds)


def listed(con, photo_id: int | None = None) -> list[dict]:
    """The files that something went wrong with, or only what went wrong with one photo."""
    of_photo = "id NOT IN (SELECT photo_id FROM deleted)" + (" AND id = :photo" if photo_id else "")
    unread = "(NOT location_checked OR people_found IS NULL OR regions_found IS NULL)"
    parts = [f"SELECT 'faces' AS kind, id AS ref, id AS photo, name AS file, problem FROM face_scans JOIN photos ON id = photo_id WHERE problem IS NOT NULL AND {of_photo}",
             f"SELECT 'contents', id, id, name, problem FROM contents JOIN photos ON id = photo_id WHERE problem IS NOT NULL AND {of_photo}",
             f"SELECT 'write', id, id, name, '' FROM photos WHERE unwritten = 2 AND {of_photo}",
             f"SELECT kind, id, id, name, why FROM errors JOIN photos ON id = photo_id WHERE (kind IN ('picture', 'play') OR kind = 'read' AND {unread}) AND {of_photo}"]
    if not photo_id:
        parts[:0] = ["SELECT 'copy' AS kind, original AS ref, NULL AS photo, original AS file, problem FROM seen_files WHERE problem IS NOT NULL",
                     "SELECT kind, ref, NULL, ref, why FROM errors WHERE kind IN ('look', 'folder', 'import')"]
    known = {(row["kind"], row["ref"]): row["why"] for row in con.execute("SELECT kind, ref, why FROM errors")}
    return [{"kind": row["kind"], "ref": str(row["ref"]), "photo": row["photo"], "file": row["file"], "what": KINDS[row["kind"]],
             "why": known.get((row["kind"], str(row["ref"]))) or why(row["problem"])}
            for row in con.execute(" UNION ALL ".join(parts), {"photo": photo_id})]


def details(con, kind: str, ref: str) -> dict | None:
    """Everything about one problem, or nothing if it is not there any more."""
    if kind == "task":
        task_id, _, position = ref.partition(":")
        row = con.execute("SELECT photo_id AS photo, photos.name AS file, original, path, problem AS why, details, failed_at AS at FROM task_items"
                          " LEFT JOIN photos ON photos.id = photo_id WHERE task_id = ? AND position = ? AND problem IS NOT NULL",
                          (task_id, position)).fetchone()
        found = row and {**dict(row), "file": row["file"] or "A photo that is gone", "photo": row["photo"] if row["file"] else None, "kind": kind, "ref": ref, "what": KINDS[kind]}
    else:
        photo_id = int(ref) if kind not in ("copy", "look", "folder", "import") and ref.isdecimal() else None
        found = next((one for one in listed(con, photo_id) if (one["kind"], one["ref"]) == (kind, ref)), None)
        row = found and con.execute("SELECT at, details FROM errors WHERE kind = ? AND ref = ?", (kind, ref)).fetchone()
        photo = photo_id and con.execute("SELECT original, path FROM photos WHERE id = ?", (photo_id,)).fetchone()
        found = found and {**found, "at": row and row["at"], "details": row and row["details"], **(dict(photo) if photo else {"original": None, "path": None})}
    if not found:
        return None
    advice = tip(f"{found['details'] or ''} {found['why']}")
    if kind == "import":
        advice = advice.replace("to read the photo folder", "to change the import folder").replace("photo folder", "import folder")
    return {**found, "tip": advice.replace(AGAIN, "Then press Try again.") if kind == "task" else advice}


def now(error: BaseException, photo=None) -> dict:
    """The same about something that a person is waiting for, and that is not kept."""
    text = technical(error)
    return {"kind": "change", "ref": "", "photo": photo and photo["id"], "file": photo and photo["name"], "original": photo and photo["original"],
            "path": photo and photo["path"], "what": KINDS["change"], "why": explain(error), "at": time.time(), "details": text,
            "tip": tip(text).replace(AGAIN, "").strip()}
