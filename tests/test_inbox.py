"""Photos in the import folder are moved in, and no file is ever lost on the way."""
import os
import shutil
import threading
from pathlib import Path

import pytest

from photocollab import inbox as module
from photocollab.config import Config
from photocollab.main import create_app

from .test_app import detail, make_photo, site  # noqa: F401
from .test_restarts import database, described, folder, import_photos, in_child, start, stopped_everywhere  # noqa: F401


@pytest.fixture(autouse=True)
def at_once(monkeypatch):
    monkeypatch.setattr(module, "SETTLED", 0)


def look(site):
    site.app.state.inbox.look(threading.Event())
    return site.owner.get("/api/library").json()


def left(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


@pytest.fixture
def drop(site):
    site.app.state.inbox.look(threading.Event())  # makes the folder
    return site.data / "import"


def test_photos_are_moved_in(site, drop):
    make_photo(drop / "1975/07/lake.jpg", 100, ["-XMP-iptcExt:PersonInImage=Mary"])
    make_photo(drop / "beach.png", 110)
    content = (drop / "beach.png").read_bytes()
    before = {p: p.read_bytes() for p in site.source.rglob("*") if p.is_file()}
    now = look(site)
    assert left(drop) == [] and now["all"] == 7 and now["inbox"]["moved"] == 2
    assert (site.library / "1975/07/19750701_000000_sc.jpg").exists() and (site.library / "Undated/beach.png").read_bytes() == content
    photos = {p["name"]: p["id"] for p in site.owner.get("/api/photos").json()["photos"]}
    lake = detail(site.owner, photos["19750701_000000_sc.jpg"])
    assert lake["moved"] and lake["original"] == "1975/07/lake.jpg" and "Mary" in str(lake["people"])
    assert not detail(site.owner, site.first)["moved"] and "moved" not in detail(site.carol, site.first)
    assert "inbox" not in site.carol.get("/api/library").json()
    site.app.state.library.scan()
    assert look(site)["all"] == 7 and before == {p: p.read_bytes() for p in site.source.rglob("*") if p.is_file()}


def test_a_file_that_is_still_being_copied_waits(site, drop, monkeypatch):
    monkeypatch.setattr(module, "SETTLED", 100)
    clock = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    make_photo(site.data / "whole.jpg", 100, size=(600, 400))
    whole = (site.data / "whole.jpg").read_bytes()
    (drop / "a.jpg").write_bytes(whole[:500])
    look(site)
    clock[0] += 99
    (drop / "a.jpg").write_bytes(whole)
    os.utime(drop / "a.jpg", (1e9, 1e9))  # as a program does that keeps the time of the file
    look(site)
    clock[0] += 99
    now = look(site)
    assert left(drop) == ["a.jpg"] and now["all"] == 5 and now["failed"]["count"] == 1  # broken.jpg
    clock[0] += 2
    assert look(site)["all"] == 6 and left(drop) == []


def test_a_file_that_changes_while_it_is_moved_stays(site, drop, monkeypatch):
    make_photo(drop / "a.jpg", 100)
    add = site.app.state.library.add

    def slow(*args, **more):
        make_photo(drop / "a.jpg", 200)
        return add(*args, **more)
    monkeypatch.setattr(site.app.state.library, "add", slow)
    assert look(site)["all"] == 6 and left(drop) == ["a.jpg"]
    monkeypatch.setattr(site.app.state.library, "add", add)
    assert look(site)["all"] == 7 and left(drop) == []


def test_photos_that_are_not_taken_in_are_put_aside(site, drop):
    twin = site.source / "copy/again.jpg"
    for name in ("one.jpg", "box/one.jpg"):
        (drop / name).parent.mkdir(exist_ok=True)
        shutil.copy(twin, drop / name)
    (drop / "film.mp4").write_bytes(b"x")
    now = look(site)
    assert left(drop) == ["Not imported/Already in PhotoCollab/box/one.jpg", "Not imported/Already in PhotoCollab/one.jpg", "film.mp4"]
    assert now["all"] == 5 and now["inbox"]["moved"] == 0
    shutil.copy(twin, drop / "one.jpg")
    look(site)
    now = look(site)
    assert "Not imported/Already in PhotoCollab/one_2.jpg" in left(drop) and (now["inbox"]["aside"], now["inbox"]["others"]) == (3, 1)

    # One that was deleted, and one that was deleted for good.
    make_photo(drop / "mine.jpg", 100)
    mine = (drop / "mine.jpg").read_bytes()
    look(site)
    photo = next(p["id"] for p in site.owner.get("/api/photos").json()["photos"] if p["name"] == "mine.jpg")
    site.owner.post("/api/photos/delete", json={"ids": [photo, site.first]})
    assert site.owner.get("/api/library").json()["only_copies"] == [photo]  # so that the owner is warned
    (drop / "mine.jpg").write_bytes(mine)
    look(site)
    assert "Not imported/Already in PhotoCollab/mine.jpg" in left(drop)
    site.owner.post("/api/tasks/erase", json={"ids": [photo]})
    site.app.state.tasks.look()
    (drop / "mine.jpg").write_bytes(mine)
    look(site)
    assert (drop / "Not imported/Deleted for good before/mine.jpg").read_bytes() == mine


def test_files_that_cannot_be_read_stay_and_say_why(site, drop):
    (drop / "bad.jpg").write_bytes(b"not a photo")
    failed = lambda now: [p for p in now["failed"]["files"] if p["kind"] == "import"]
    (problem,) = failed(look(site))
    assert (problem["file"], problem["why"]) == ("bad.jpg", "The file is damaged or is not really a photo.") and left(drop) == ["bad.jpg"]
    found = site.owner.get("/api/problem", params={"kind": "import", "ref": "bad.jpg"}).json()
    assert "UnidentifiedImageError" in found["details"] and found["tip"]
    assert failed(look(site)) == [problem]
    assert site.owner.post("/api/retry").status_code == 200
    assert len(failed(look(site))) == 1
    make_photo(drop / "bad.jpg", 100)
    now = look(site)
    assert failed(now) == [] and now["all"] == 6 and left(drop) == []
    (drop / "bad.jpg").write_bytes(b"not a photo")
    look(site)
    (drop / "bad.jpg").unlink()
    assert failed(look(site)) == []


def test_nothing_is_taken_in_that_cannot_be_removed(site, drop, monkeypatch):
    make_photo(drop / "a.jpg", 100)
    access = os.access
    monkeypatch.setattr(module.os, "access", lambda *args: False)
    now = look(site)
    assert now["all"] == 5 and left(drop) == ["a.jpg"]
    assert "change the import folder" in site.owner.get("/api/problem", params={"kind": "import", "ref": "a.jpg"}).json()["tip"]

    # The system said that it could be removed, but then it could not.
    monkeypatch.setattr(module.os, "access", access)
    unlink = Path.unlink

    def refuse(path, *args, **more):
        if path.name == "a.jpg":
            raise PermissionError(13, "Permission denied")
        return unlink(path, *args, **more)
    monkeypatch.setattr(Path, "unlink", refuse)
    site.owner.post("/api/retry")
    now = look(site)
    assert now["all"] == 6 and left(drop) == ["a.jpg"]
    assert "could not be taken out" in next(p for p in now["failed"]["files"] if p["kind"] == "import")["why"]
    monkeypatch.setattr(Path, "unlink", unlink)
    site.owner.post("/api/retry")
    assert look(site)["all"] == 6 and left(drop) == []


@pytest.mark.parametrize("wrong", ["photos", "data", ".", "data/library", "data/library/Undated"])
def test_the_folders_of_photocollab_are_never_emptied(site, wrong):
    everything = left(site.data.parent)
    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0, inbox=site.data.parent / wrong))
    app.state.inbox.look(threading.Event())
    assert left(site.data.parent) == everything
    with app.state.db.read() as con:
        assert "import folder is" in con.execute("SELECT why FROM errors WHERE kind = 'import'").fetchone()[0]


def test_a_chosen_folder_inside_the_photo_folder(site):
    chosen = site.source / "new"
    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0, inbox=chosen))
    app.state.inbox.look(threading.Event())
    with app.state.db.read() as con:
        assert con.execute("SELECT why FROM errors WHERE kind = 'import'").fetchone()[0] == "The file is missing."
    make_photo(chosen / "a.jpg", 100)
    app.state.library.scan()
    with app.state.db.read() as con:
        assert not con.execute("SELECT 1 FROM photos WHERE original LIKE '%a.jpg'").fetchone()
    app.state.inbox.look(threading.Event())
    with app.state.db.read() as con:
        assert con.execute("SELECT moved FROM photos WHERE original = 'a.jpg'").fetchone()[0] == module.GONE
        assert not con.execute("SELECT 1 FROM errors WHERE kind = 'import'").fetchone()
    assert left(chosen) == []


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    return now


def test_emptied_folders_are_removed_once_nothing_arrives(site, drop, clock):
    make_photo(drop / "box/1/a.jpg", 100)
    make_photo(drop / "other/a.jpg", 110)
    (drop / "other/notes.txt").write_text("keep")
    (drop / "mine").mkdir()
    for name in ("box/.DS_Store", "box/1/.DS_Store", "box/1/._a.jpg", "box/1/Thumbs.db", "mine/.DS_Store", "other/.DS_Store"):
        (drop / name).write_bytes(b"x")
    assert look(site)["inbox"]["others"] == 1
    (drop / "big.mov").write_bytes(b"x")
    for _ in range(10):  # a file that is copied for a long time, in another folder
        clock[0] += 50
        with (drop / "big.mov").open("ab") as file:
            file.write(b"x")
        look(site)
        assert (drop / "box/1").is_dir()
    clock[0] += 59
    look(site)
    assert (drop / "box/1").is_dir()
    clock[0] += 1
    look(site)
    assert not (drop / "box").exists() and left(drop) == ["big.mov", "mine/.DS_Store", "other/.DS_Store", "other/notes.txt"]
    (drop / "other/notes.txt").unlink()
    look(site)
    assert not (drop / "other").exists() and (drop / "mine").is_dir()


def test_a_new_folder_keeps_the_emptied_ones(site, drop, clock):
    make_photo(drop / "box/a.jpg", 100)
    look(site)
    clock[0] += 59
    (drop / "box/2").mkdir()
    look(site)
    clock[0] += 59
    look(site)
    assert (drop / "box/2").is_dir()
    clock[0] += 1
    look(site)
    assert (drop / "box/2").is_dir()  # nothing was in it yet


def test_what_arrives_while_photos_are_moved_keeps_the_folders(site, drop, clock, monkeypatch):
    make_photo(drop / "box/a.jpg", 100)
    add = site.app.state.library.add

    def slow(*args, **more):
        clock[0] += 500
        (drop / "film.mov").write_bytes(b"x")
        return add(*args, **more)
    monkeypatch.setattr(site.app.state.library, "add", slow)
    look(site)
    look(site)
    assert left(drop) == ["film.mov"] and (drop / "box").is_dir()
    clock[0] += 60
    look(site)
    assert not (drop / "box").exists()


def test_folders_emptied_before_a_restart_are_removed(site, drop, clock, tmp_path):
    make_photo(drop / "box/1/a.jpg", 100)
    (drop / "twins").mkdir()
    shutil.copy(site.source / "copy/again.jpg", drop / "twins/one.jpg")
    look(site)
    (drop / "mine").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".DS_Store").write_bytes(b"x")
    (drop / "twins").rmdir()
    (drop / "twins").symlink_to(outside)
    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    app.state.inbox.look(threading.Event())
    assert (drop / "box/1").is_dir()
    clock[0] += 60
    app.state.inbox.look(threading.Event())
    assert not (drop / "box").exists() and (drop / "mine").is_dir() and (outside / ".DS_Store").exists()
    assert left(drop) == ["Not imported/Already in PhotoCollab/twins/one.jpg"]


def test_a_photo_is_never_filed_over_an_unknown_file(site, drop):
    stray = site.library / "Undated/a.jpg"
    stray.write_bytes(b"the only copy")
    make_photo(drop / "a.jpg", 100)
    look(site)
    assert stray.read_bytes() == b"the only copy" and (site.library / "Undated/a_2.jpg").exists()


def test_several_photos_at_once(site, drop, monkeypatch):
    """They are copied together, twins among them are still noticed, and a bad one does not hold up the others."""
    monkeypatch.setattr(module, "WORKERS", 4)
    together, copy = threading.Barrier(4, timeout=20), site.app.state.inbox._copy

    def meet(number, *args):
        if number < 4:
            together.wait()  # which fails unless four are being copied at the same time
        return copy(number, *args)
    monkeypatch.setattr(site.app.state.inbox, "_copy", meet)
    for number in range(8):
        make_photo(drop / f"{number}.jpg", 100 + 10 * number)
    shutil.copy(drop / "2.jpg", drop / "3.jpg")
    (drop / "5.jpg").write_bytes(b"not a photo")
    now = look(site)
    assert now["all"] == 11 and now["inbox"]["moved"] == 6 and now["inbox"]["done"] == 8
    assert left(drop) == ["5.jpg", "Not imported/Already in PhotoCollab/3.jpg"]
    assert not list(site.library.glob(".*"))


def test_stopping_with_copies_made_ahead(site, drop, monkeypatch):
    monkeypatch.setattr(module, "WORKERS", 4)
    stopping, move = threading.Event(), site.app.state.inbox._move

    def last(*args):
        move(*args)
        stopping.set()
    monkeypatch.setattr(site.app.state.inbox, "_move", last)
    for number in range(8):
        make_photo(drop / f"{number}.jpg", 100 + 10 * number)
    site.app.state.inbox.look(stopping)
    assert left(drop) == [f"{number}.jpg" for number in range(1, 8)] and not list(site.library.glob(".*"))
    monkeypatch.setattr(site.app.state.inbox, "_move", move)
    assert look(site)["all"] == 13 and left(drop) == []


def test_stopped_while_moving_photos_in(folder, tmp_path):  # noqa: F811
    """Whenever PhotoCollab is stopped, each photo is in the import folder, in the library, or in both, and in the end only moved."""
    make_photo(folder / "data/import/a.jpg", 100)
    make_photo(folder / "data/import/1975/b.jpg", 120)
    shutil.copy(folder / "photos/beach.jpg", folder / "data/import/twin.jpg")
    os.utime(folder / "data/import/twin.jpg", (1e9, 1e9))
    in_child(lambda: import_photos(start(folder)))

    def whole(f):
        in_child(lambda: start(f).inbox.look(threading.Event()))
        con, library = database(f), f / "data/library"
        photos = con.execute("SELECT * FROM photos").fetchall()
        assert left(f / "data/import") == ["Not imported/Already in PhotoCollab/twin.jpg"]
        assert {str(p.relative_to(library)) for p in library.rglob("*") if p.is_file()} == {p["path"] for p in photos}
        assert sorted(p["original"] for p in photos if p["moved"]) == ["1975/b.jpg", "a.jpg"] and len(photos) == 5
        assert all(p["moved"] in (0, module.GONE) for p in photos)
        assert not con.execute("SELECT 1 FROM errors").fetchone()
        described(con, library)

    stopped_everywhere(folder, tmp_path, lambda f: start(f).inbox.look(threading.Event()), whole)
