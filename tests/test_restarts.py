"""Stops PhotoCollab dead at many moments of each job, starts it again and checks that nothing is lost, doubled or half done."""
import os
import re
import sqlite3
import sys
import traceback
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import photocollab
from photocollab import metadata
from photocollab.config import Config
from photocollab.faces import Face
from photocollab.main import create_app

from .test_app import HEADERS, make_photo

APP = str(Path(photocollab.__file__).parent)
STOPS = int(os.environ.get("STOPS", 5))  # how many moments to try for each job; use a large number to try them all


class Faces:
    processor = {"gpu": None, "why": None}
    length = 8

    def find(self, path):
        with Image.open(path) as image:
            shade = image.convert("RGB").getpixel((5, 5))[0]
        look = np.eye(8, dtype=np.float32)[0 if shade < 100 else 1]
        return [Face(.1, .2, .2, .3, 100, look)]


    def look_at(self, path, box):
        return Face(*box, 100, np.eye(8, dtype=np.float32)[0])


class Contents:
    processor = {"gpu": None, "why": None}

    def picture(self, path):
        with Image.open(path) as image:
            image.load()
        return np.ones(4, np.float32) / 2


class Broken(Contents):
    def picture(self, path):
        raise OSError("broken")


def start(folder):
    app = create_app(Config(source=folder / "photos", data=folder / "data", scan_minutes=0))
    app.state.finder.engine, app.state.contents.engine = Faces(), Contents()
    return app.state


def import_photos(state):
    state.library.scan()


def look_at_photos(state):
    state.pictures.look()
    state.enlarged.look()
    state.contents.look()
    state.finder.look()


def write_details(state):
    state.writer.look()


def work(state):
    state.tasks.look()
    import_photos(state)
    look_at_photos(state)
    write_details(state)


def in_child(action, stop_at=None):
    """Do something in a process of its own that dies at the given line of our code. Returns how many lines it ran, or None if it died."""
    out, into = os.pipe()
    pid = os.fork()
    if not pid:
        code, lines = 1, 0

        def step(frame, event, _):
            nonlocal lines
            if not frame.f_code.co_filename.startswith(APP):
                return None
            if event == "line":
                lines += 1
                if lines == stop_at:
                    os._exit(9)
            return step

        try:
            sys.settrace(step)
            action()
            sys.settrace(None)
            os.write(into, str(lines).encode())
            code = 0
        except BaseException:
            sys.settrace(None)
            traceback.print_exc()
        finally:
            os._exit(code)
    os.close(into)
    with os.fdopen(out) as result:
        lines = result.read()
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert code in (0, 9)
    return int(lines) if code == 0 else None


def database(folder):
    con = sqlite3.connect(folder / "data/photocollab.db")
    con.row_factory = sqlite3.Row
    return con


def check(folder):
    """Every photo is there once, whole, and was looked at by every job."""
    con, library = database(folder), folder / "data/library"
    photos = con.execute("SELECT * FROM photos").fetchall()
    files = {str(p.relative_to(library)) for p in library.rglob("*") if p.is_file()}
    assert files == {p["path"] for p in photos} | {p["path"] + ".xmp" for p in photos if p["path"].endswith(".bmp") and p["description"]}
    assert len(photos) == len({p["sha256"] for p in photos}) == len(list((folder / "photos").glob("*.*"))) - 1  # one is an exact copy
    assert not list((folder / "data/cache").rglob("*.tmp"))
    for photo in photos:
        for path in (library / photo["path"], folder / f"data/cache/{photo['id'] % 256:02x}/{photo['id']}-thumb.webp"):
            with Image.open(path) as image:
                image.load()
        assert not photo["unwritten"] and not photo["replacing"] and photo["location_checked"] and photo["people_found"] is not None
        assert photo["regions_found"] is not None
        for table, times in (("face_scans", 1), ("contents", 1), ("faces", 1)):
            assert con.execute(f"SELECT count(*) FROM {table} WHERE photo_id = ?", (photo["id"],)).fetchone()[0] == times
    assert con.execute("SELECT count(*) FROM seen_files").fetchone()[0] == len(list((folder / "photos").glob("*.*")))
    return con, library


def described(con, library):
    """What the files say about their people, which must be what the database says."""
    for photo in con.execute("SELECT * FROM photos").fetchall():
        tags = metadata.read([library / photo["path"]])[str(library / photo["path"])]
        names = [row[0] for row in con.execute("SELECT name FROM people JOIN photo_people ON person_id = id WHERE photo_id = ?", (photo["id"],))]
        written = tags.get("PersonInImage", [])
        assert ([written] if isinstance(written, str) else written) == names
        boxes = [box["Name"] for box in metadata.found_regions(tags).get("RegionList", [])]
        assert boxes == [row[0] for row in con.execute("SELECT name FROM people JOIN faces ON person_id = people.id WHERE photo_id = ?",
                                                       (photo["id"],))]
        details = [entry.get("PersonDescription") for entry in metadata.found_people(tags)]
        assert details == [row[0] or None for row in con.execute(
            "SELECT description FROM people JOIN photo_people ON person_id = id WHERE photo_id = ?", (photo["id"],))]


@pytest.fixture
def folder(tmp_path):
    base = tmp_path / "base"
    make_photo(base / "photos/19780701-120100_s_sc.jpg", 20)
    make_photo(base / "photos/beach.jpg", 40)
    make_photo(base / "photos/lake.png", 160)
    make_photo(base / "photos/lake again.png", 160)
    return base


def copies(folder, tmp_path, lines):
    """Fresh copies of a folder, each with the moment to stop at."""
    moments = sorted({round(1 + i * (lines - 1) / max(1, min(STOPS, lines) - 1)) for i in range(min(STOPS, lines))})
    for moment in moments:
        copy = tmp_path / "copy"
        os.system(f"rm -rf '{copy}' && cp -a '{folder}' '{copy}'")
        yield copy, moment


def whose_is_known(folder):
    """Everything that changed belongs to an action, and what was still to be done for a person is theirs."""
    con = database(folder)
    assert not con.execute("SELECT 1 FROM history WHERE action_id IS NULL OR action_id NOT IN (SELECT id FROM actions)").fetchone()
    assert not con.execute("SELECT 1 FROM tasks LEFT JOIN actions ON actions.id = action_id WHERE user_id IS NULL").fetchone()


def stopped_everywhere(folder, tmp_path, job, then):
    whole = tmp_path / "whole"
    os.system(f"cp -a '{folder}' '{whole}'")
    lines = in_child(lambda: job(whole))
    for copy, moment in copies(folder, tmp_path, lines):
        in_child(lambda: job(copy), moment)
        in_child(lambda: work(start(copy)))
        try:
            then(copy)
            whose_is_known(copy)
        except Exception as error:
            raise AssertionError(f"Stopped at line {moment} of {lines}: {error!r}") from error


def test_stopped_while_importing(folder, tmp_path):
    stopped_everywhere(folder, tmp_path, lambda f: import_photos(start(f)), check)


def test_stopped_while_looking_at_photos(folder, tmp_path):
    """Someone is known already, so a new photo of them is also tagged and written."""
    in_child(lambda: name_mary(folder))
    make_photo(folder / "photos/19790101-000100_s_sc.jpg", 60)

    def look(f):
        state = start(f)
        import_photos(state)
        look_at_photos(state)

    def tagged(f):
        con, library = check(f)
        assert con.execute("SELECT count(*) FROM photo_people").fetchone()[0] == 3
        described(con, library)

    stopped_everywhere(folder, tmp_path, look, tagged)


def client(state_folder):
    app = create_app(Config(source=state_folder / "photos", data=state_folder / "data", scan_minutes=0))
    app.state.finder.engine, app.state.contents.engine = Faces(), Contents()
    return app, TestClient(app, headers=HEADERS)


def name_mary(folder):
    app, owner = client(folder)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    work(app.state)
    with app.state.db.read() as con:
        face = con.execute("SELECT faces.id FROM faces JOIN photos ON photos.id = photo_id WHERE original = 'beach.jpg'").fetchone()[0]
    assert owner.post(f"/api/faces/{face}/name", json={"name": "Mary"}).status_code == 200
    app.state.tasks.look()


def test_stopped_while_taking_old_groups_apart(folder, tmp_path):
    """A stranger that an older version put in someone's group never gets their name."""
    in_child(lambda: name_mary(folder))
    con = database(folder)
    con.execute("UPDATE faces SET group_id = (SELECT max(group_id) FROM faces WHERE person_id IS NOT NULL)")
    con.execute("PRAGMA user_version = 0")
    con.commit()
    con.close()

    def apart(f):
        con, _ = check(f)
        assert [tuple(row) for row in con.execute("SELECT count(*), count(person_id) FROM faces GROUP BY group_id ORDER BY 1")] == [(1, 0), (2, 2)]

    stopped_everywhere(folder, tmp_path, lambda f: start(f).finder.look(), apart)


def test_stopped_while_writing_details(folder, tmp_path):
    def describe():
        name_mary(folder)
        state = start(folder)
        with state.db.write() as con:
            state.library.set_details(con, con.execute("SELECT id FROM people").fetchone()[0], "Born Smith", [])

    in_child(describe)
    stopped_everywhere(folder, tmp_path, lambda f: write_details(start(f)), lambda f: described(*check(f)))


def test_stopped_while_naming_a_drawn_face(folder, tmp_path):
    """A name that was saved is kept, and the face is looked at and the file written later."""
    in_child(lambda: name_mary(folder))
    saved = tmp_path / "saved"

    def draw(f):
        saved.unlink(missing_ok=True)
        state = start(f)
        with state.db.read() as con:
            photo = con.execute("SELECT id FROM photos WHERE original LIKE 'lake%'").fetchone()[0]
        face_id = state.finder.add_drawn(photo, (.6, .5, .2, .3))
        with state.library.change() as con:
            face = con.execute("SELECT *, NULL AS name FROM faces WHERE id = ?", (face_id,)).fetchone()
            state.library.name_one_face(con, face, "Ann")
        saved.touch()
        state.finder.recognize(face_id)
        write_details(state)

    def kept(f):
        con, library = database(f), f / "data/library"
        assert not con.execute("SELECT 1 FROM faces WHERE unseen").fetchone()
        assert not con.execute("SELECT 1 FROM photos WHERE unwritten OR replacing").fetchone()
        assert not list(library.rglob(".*"))
        rows = con.execute("SELECT name, look FROM faces LEFT JOIN people ON people.id = person_id WHERE faces.x = .6").fetchall()
        assert len(rows) <= 1 and all(np.frombuffer(row["look"], np.float32).any() for row in rows)
        if saved.exists():
            assert [row["name"] for row in rows] == ["Ann"]
        described(con, library)

    stopped_everywhere(folder, tmp_path, draw, kept)


@pytest.mark.parametrize("new", [{"description": "At the lake"}, {"date": {"k": "month", "y": 1980, "m": 6}, "description": "At the lake"}])
def test_stopped_while_saving_a_change(folder, tmp_path, new):
    """A change is either made in both the database and the file, or in neither."""
    make_photo(folder / "photos/old.bmp", 200)
    in_child(lambda: work(start(folder)))

    def save(f):
        state = start(f)
        for photo_id in (1, 2, 3, 4):
            with state.library.change() as con:
                state.library.snapshot(con, photo_id)
                state.library.update(con, photo_id, **new)

    def same(f):
        con, library = check(f)
        for photo in con.execute("SELECT * FROM photos").fetchall():
            path = library / photo["path"]
            path = metadata.sidecar(path) if path.suffix == ".bmp" and photo["description"] else path
            assert metadata.read([path])[str(path)].get("Description", "") == photo["description"]
            assert (photo["description"] != "") == (con.execute("SELECT count(*) FROM changes WHERE photo_id = ?", (photo["id"],)).fetchone()[0] == 1)

    stopped_everywhere(folder, tmp_path, save, same)


def test_stopped_while_doing_tasks(folder, tmp_path):
    """Every photo of a task is done once, whenever PhotoCollab was stopped, and can then be undone."""
    def give():
        name_mary(folder)
        _, owner = client(folder)
        owner.post("/api/login", json={"username": "Owner", "password": "long enough"})
        assert owner.post("/api/photos/delete", json={"ids": [3]}).status_code == 200
        for path, body in (("change", {"ids": [2, 1], "location": {"name": "Lake", "lat": 1, "lon": 2}}), ("erase", {"ids": [3]})):
            assert owner.post(f"/api/tasks/{path}", json=body).status_code == 200

    def done(f):
        con, library = database(f), f / "data/library"
        photos = con.execute("SELECT * FROM photos").fetchall()
        assert {p["id"]: p["location_label"] for p in photos} == {1: "Lake", 2: "Lake"}
        assert {str(p.relative_to(library)) for p in library.rglob("*") if p.is_file()} == {p["path"] for p in photos}
        assert not con.execute("SELECT 1 FROM tasks WHERE finished_at IS NULL").fetchone()
        changes = [row[0] for row in con.execute("SELECT change_id FROM task_items WHERE change_id IS NOT NULL AND task_id ="
                                                 " (SELECT id FROM tasks WHERE kind = 'change') ORDER BY position")]
        placed = [row[0] for row in con.execute("SELECT id FROM changes WHERE json_extract(before, '$.location') IS NULL"
                                                " AND id > (SELECT max(change_id) FROM task_items JOIN tasks ON tasks.id = task_id WHERE kind = 'name')")]
        assert changes == placed and len(changes) == 2
        for photo in photos:
            assert metadata.location(metadata.read([library / photo["path"]])[str(library / photo["path"])])["lat"] == 1
        described(con, library)

    in_child(give)
    stopped_everywhere(folder, tmp_path, lambda f: start(f).tasks.look(), done)


def test_stopped_while_renaming(folder, tmp_path):
    def rename():
        name_mary(folder)
        _, owner = client(folder)
        owner.post("/api/login", json={"username": "Owner", "password": "long enough"})
        mary = owner.get("/api/library").json()["people"][0]
        assert owner.patch(f"/api/people/{mary['id']}", json={"name": "Ann"}).json()["task"]

    def renamed(f):
        con, library = database(f), f / "data/library"
        assert [row[0] for row in con.execute("SELECT name FROM people")] == ["Ann"]
        assert not con.execute("SELECT 1 FROM tasks WHERE finished_at IS NULL").fetchone()
        described(con, library)

    in_child(rename)
    stopped_everywhere(folder, tmp_path, lambda f: start(f).tasks.look(), renamed)


def test_stopped_while_finishing_a_new_name_for_the_next(folder, tmp_path):
    """The last new name counts if it was saved, and otherwise the one before."""
    saved = tmp_path / "saved"

    def sign_in(f):
        _, owner = client(f)
        owner.post("/api/login", json={"username": "Owner", "password": "long enough"})
        return owner, owner.get("/api/library").json()["people"][0]["id"]

    def first():
        name_mary(folder)
        owner, mary = sign_in(folder)
        assert owner.patch(f"/api/people/{mary}", json={"name": "Ann"}).json()["task"]

    def again(f):
        saved.unlink(missing_ok=True)
        owner, person = sign_in(f)
        assert owner.patch(f"/api/people/{person}", json={"name": "Eve"}).status_code == 200
        saved.touch()

    def renamed(f):
        con, library = database(f), f / "data/library"
        names = [row[0] for row in con.execute("SELECT name FROM people")]
        assert names == ["Eve"] or names == ["Ann"] and not saved.exists()
        assert not con.execute("SELECT 1 FROM tasks WHERE finished_at IS NULL").fetchone()
        assert not con.execute("SELECT 1 FROM photos WHERE unwritten OR replacing").fetchone()
        described(con, library)

    in_child(first)
    stopped_everywhere(folder, tmp_path, again, renamed)


def test_stopped_while_refiling(folder, tmp_path):
    """Photos whose date was not understood by an older version are filed again."""
    in_child(lambda: work(start(folder)))
    con = database(folder)
    (row,) = con.execute("SELECT * FROM photos WHERE original LIKE '1978%'").fetchall()
    os.rename(folder / "data/library" / row["path"], folder / "data/library/Undated/x.jpg")
    con.execute("UPDATE photos SET path = 'Undated/x.jpg', date = NULL, location_checked = 0, people_found = NULL WHERE id = ?", (row["id"],))
    con.commit()
    con.close()

    def filed(f):
        con, _ = check(f)
        assert con.execute("SELECT path FROM photos WHERE original LIKE '1978%'").fetchone()[0] == row["path"]

    stopped_everywhere(folder, tmp_path, lambda f: import_photos(start(f)), filed)


def test_stopped_while_deleting_for_good(folder, tmp_path):
    """A photo is either there with its file, or gone with it, and it does not come back."""
    in_child(lambda: name_mary(folder))

    def erase(f):
        state = start(f)
        for photo_id in (1, 2):
            with state.db.write() as con:
                con.execute("INSERT INTO deleted VALUES (?, 0)", (photo_id,))
            with state.library.change() as con:
                state.library.erase(con, photo_id)

    def gone(f):
        con, library = database(f), f / "data/library"
        photos = con.execute("SELECT * FROM photos").fetchall()
        assert {str(p.relative_to(library)) for p in library.rglob("*") if p.is_file()} == {p["path"] for p in photos}
        kept, erased = {p["id"] for p in photos}, {row[0] for row in con.execute("SELECT photo_id FROM erased")}
        assert kept | erased == {1, 2, 3} and not kept & erased
        assert not con.execute("SELECT count(*) FROM people WHERE id NOT IN (SELECT person_id FROM photo_people)").fetchone()[0]

    stopped_everywhere(folder, tmp_path, erase, gone)


def test_tidying_leaves_other_files(folder):
    in_child(lambda: work(start(folder)))
    library = folder / "data/library"
    (library / "mine.jpg").write_text("not from PhotoCollab")
    (library / ".DS_Store").write_text("")
    (library / ".5.working.jpg").write_text("half")
    start(folder)
    assert (library / "mine.jpg").exists() and (library / ".DS_Store").exists() and not (library / ".5.working.jpg").exists()


def test_failed_files_are_listed_and_tried_again(folder):
    broken = folder / "photos/broken.jpg"
    good = (folder / "photos/beach.jpg").read_bytes()
    broken.write_bytes(b"x" * len(good) + b"y")
    os.utime(broken, (1e9, 1e9))
    app, owner = client(folder)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    app.state.contents.engine = Broken()
    work_without = app.state
    work_without.library.scan()
    work_without.contents.look()
    failed = owner.get("/api/library").json()["failed"]
    assert failed["count"] == 4
    assert {"kind": "copy", "ref": "broken.jpg", "photo": None, "file": "broken.jpg", "what": "Not copied",
            "why": "The file is damaged or is not really a photo."} in failed["files"]
    assert TestClient(app, headers=HEADERS).post("/api/retry").status_code == 401

    app.state.contents.engine = Contents()
    broken.write_bytes(good + b"y")  # as long as before, with the same time
    os.utime(broken, (1e9, 1e9))
    app.state.library.scan()
    assert owner.get("/api/library").json()["failed"]["count"] == 4  # not again at every scan
    work(start(folder))
    assert owner.get("/api/library").json()["failed"] == {"count": 0, "files": []}
    assert len(owner.get("/api/photos").json()["photos"]) == 4


def test_releases_are_kept():
    """The version in the app is the newest one in the list of releases."""
    text = (Path(__file__).parents[1] / "RELEASES.md").read_text()
    assert re.search(r"^## (\S+)", text, re.M)[1] == photocollab.__version__
