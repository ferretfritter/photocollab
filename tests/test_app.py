import io
import json
import os
import shutil
import sqlite3
import subprocess
import time
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photocollab import addresses, bundle, dates, history, main, maps, metadata, places
from photocollab.config import Config
from photocollab.main import create_app

HEADERS = {"X-PhotoCollab": "1"}
SUMMER = {"k": "season", "y": 1978, "s": 7}


def make_photo(path, shade, tags=(), size=(60, 40)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (shade, 90, 40)).save(path)
    if tags:
        subprocess.run(["exiftool", "-q", "-overwrite_original", *tags, path], check=True)
    os.utime(path, (time.time() - 60,) * 2)


def tags(path):
    return json.loads(subprocess.run(["exiftool", "-json", "-G1", path], capture_output=True, text=True, check=True).stdout)[0]


@pytest.fixture
def site(tmp_path):
    source = tmp_path / "photos"
    make_photo(source / "box2/scan_0147.jpg", 1, ["-EXIF:DateTimeOriginal=2011:05:06 10:00:00", "-XMP-dc:Subject=holiday"])
    make_photo(source / "box2/scan_0148.jpg", 2)
    make_photo(source / "1981/12/19811225_091500_sc.jpg", 3)
    make_photo(source / "1966/06/wedding.png", 4)
    make_photo(source / "copy/again.jpg", 5)
    (source / "copy/twin.jpg").write_bytes((source / "copy/again.jpg").read_bytes())
    os.utime(source / "copy/twin.jpg", (time.time() - 60,) * 2)
    (source / "broken.jpg").write_bytes(b"not a photo")
    os.utime(source / "broken.jpg", (time.time() - 60,) * 2)
    app = create_app(Config(source=source, data=tmp_path / "data", scan_minutes=0))
    app.state.library.scan()

    def client(name, password="long enough"):
        c = TestClient(app, headers=HEADERS)
        if name:
            assert c.post("/api/login", json={"username": name, "password": password}).status_code == 200
        return c

    owner = client(None)
    assert owner.post("/api/setup", json={"username": "Owner", "password": "long enough"}).status_code == 200
    ids = {p["name"]: p["id"] for p in owner.get("/api/photos").json()["photos"]}
    album = owner.post("/api/albums", json={"name": "Lake"}).json()["id"]
    users = {n: owner.post("/api/users", json={"username": n, "password": "long enough"}).json()["id"] for n in ("Carol", "Ray")}
    owner.patch(f"/api/albums/{album}", json={"add": [ids["scan_0147.jpg"], ids["scan_0148.jpg"]], "users": list(users.values())})
    return SimpleNamespace(app=app, source=source, data=tmp_path / "data", library=tmp_path / "data/library", owner=owner,
                           carol=client("carol"), ray=client("Ray"), client=client, ids=ids, album=album, users=users,
                           first=ids["scan_0147.jpg"], second=ids["scan_0148.jpg"])


def detail(client, photo_id):
    return client.get(f"/api/photos/{photo_id}").json()


def suggest(client, photo_id, kind, value, face=None):
    return client.post(f"/api/photos/{photo_id}/suggestions/{kind}", json={"value": value} | ({"face": face} if face else {}))


def tag(state, photo_id, *names):
    """Put names on a photo without a face, as those in its file are, or those that were typed before 0.9.55."""
    with history.by_app("import"), state.library.change() as con:
        state.library.snapshot(con, photo_id)
        state.library.update(con, photo_id, people=[*state.library.people_of(con, photo_id), *names])


def add_face(state, photo_id):
    """A face without a name, for tests that do not look for faces."""
    with history.by_app("faces"), state.db.write() as con:
        return con.execute("INSERT INTO faces (photo_id, group_id, x, y, w, h, score, look) SELECT ?, coalesce(max(id), 0) + 1, .4, .4, .2, .2, 1, ?"
                           " FROM faces", (photo_id, np.eye(128, dtype=np.float32)[photo_id].tobytes())).lastrowid


def comment(client, photo_id, text, reply_to=None, place="photos"):
    return client.post(f"/api/{place}/{photo_id}/comments", json={"text": text, "reply_to": reply_to})


def decide(client, suggestion, approve=True, value=None):
    return client.post(f"/api/suggestions/{suggestion['id']}/decide", json={"approve": approve, "value": value})


def approve_albums(site):
    """Approve everything that users changed in their albums."""
    for album in site.owner.get("/api/review/albums").json():
        one = [album[key]["id"] for key in ("new_name", "new_details", "delete") if album[key]]
        ids = one + [change["id"] for change in album["add"] + album["remove"]]
        assert site.owner.post(f"/api/albums/{album['id']}/decide", json={"approve": ids}).status_code == 200


def test_import_files_by_date_and_leaves_originals_alone(site):
    paths = {str(p.relative_to(site.library)) for p in site.library.rglob("*") if p.is_file()}
    assert "1981/12/19811225_091500_sc.jpg" in paths
    assert "1966/06/19660601_000000_sc.png" in paths  # from its folder
    assert "Undated/scan_0147.jpg" in paths  # its only date is the day it was scanned
    assert len(paths) == 5  # the twin and the broken file are left out
    assert site.app.state.library.status["problems"] == 1
    before = {p: (p.read_bytes(), p.stat().st_mtime) for p in site.source.rglob("*") if p.is_file()}
    site.app.state.library.scan()
    assert site.app.state.library.status["total"] == 0
    site.owner.post("/api/photos/change", json={"ids": list(site.ids.values()), "description": "x", "date": SUMMER})
    assert before == {p: (p.read_bytes(), p.stat().st_mtime) for p in site.source.rglob("*") if p.is_file()}


def test_a_decade_shows_the_photos_of_all_its_years(site):
    names = lambda who, value: [p["name"] for p in who.get("/api/photos", params={"view": "decade", "value": value}).json()["photos"]]
    for photo, year in ((site.first, 1980), (site.second, 1989), (site.ids["again.jpg"], 1990)):
        site.owner.post("/api/photos/change", json={"ids": [photo], "date": {"k": "year", "y": year}})
    assert [name[:4] for name in names(site.owner, 1980)] == ["1980", "1981", "1989"]
    assert [name[:4] for name in names(site.owner, 1990)] == ["1990"] and names(site.owner, 1970) == names(site.owner, "") == []
    assert [name[:4] for name in names(site.carol, 1980)] == ["1980", "1989"]  # only what is shared with her


def test_suggest_approve_and_undo(site):
    assert suggest(site.carol, site.first, "date", SUMMER).status_code == 200
    suggest(site.ray, site.first, "date", {"k": "month", "y": 1979, "m": 7})
    suggest(site.carol, site.first, "description", "The dock.\n-Artist=<b>&")
    suggest(site.ray, site.first, "person", "Uncle Frank", add_face(site.app.state, site.first))
    seen = detail(site.ray, site.first)
    assert [s["label"] for s in seen["suggestions"]][:2] == ["Summer 1978", "July 1979"]
    assert "original" not in seen and "path" not in seen["suggestions"][0]
    assert site.owner.get("/api/library").json()["review"] == 1

    review = detail(site.owner, site.first)["suggestions"]
    assert review[0]["path"] == "1978/07/19780701_000000_sc.jpg"
    everything = {"ids": [s["id"] for s in review]}
    assert site.owner.post(f"/api/photos/{site.first}/approve", json=everything).status_code == 400  # two dates
    done = decide(site.owner, review[0]).json()
    assert done["path"] == "1978/07/19780701_000000_sc.jpg"
    review = [s for s in detail(site.owner, site.first)["suggestions"] if s["status"] == "pending"]
    assert [s["kind"] for s in review] == ["description", "person"]  # the other date was set aside
    change = site.owner.post(f"/api/photos/{site.first}/approve", json={"ids": [s["id"] for s in review]}).json()["change"]

    written = tags(site.library / done["path"])
    assert written["ExifIFD:DateTimeOriginal"] == "1978:07:01 00:00:00"
    assert str(written["XMP-photoshop:DateCreated"]) == "1978"
    assert written["XMP-dc:Subject"] == ["holiday", "Approximate date: Summer 1978"]
    assert written["XMP-iptcExt:PersonInImage"] == "Uncle Frank"
    assert "<b>&" in written["XMP-dc:Description"] and "IFD0:Artist" not in written
    assert written["XMP-photoshop:Source"] == "sc"
    assert not (site.library / "Undated/scan_0147.jpg").exists()

    assert site.owner.post("/api/undo", json={"ids": [done["change"]]}).status_code == 400  # not the latest
    assert site.owner.post("/api/undo", json={"ids": [done["change"], change]}).status_code == 200
    back = detail(site.owner, site.first)
    assert back["folder"] == "Undated" and not back["people"] and not back["description"]
    assert [s["status"] for s in back["suggestions"]] == ["pending"] * 4
    written = tags(site.library / "Undated/scan_0147.jpg")
    assert written["XMP-dc:Subject"] == "holiday" and "XMP-iptcExt:PersonInImage" not in written


def test_edit_and_disapprove(site):
    suggest(site.carol, site.first, "date", SUMMER)
    suggest(site.carol, site.first, "description", "Not sure")
    date, text = detail(site.owner, site.first)["suggestions"]
    assert decide(site.owner, date, value={"k": "day", "y": 1978, "m": 2, "d": 30}).status_code == 400
    assert decide(site.owner, date, value={"k": "month", "y": 1978, "m": 8}).json()["path"].startswith("1978/08/")
    before = (site.library / "1978/08/19780801_000000_sc.jpg").read_bytes()
    assert decide(site.owner, text, approve=False).status_code == 200
    assert decide(site.owner, text).status_code == 404
    assert (site.library / "1978/08/19780801_000000_sc.jpg").read_bytes() == before
    assert detail(site.carol, site.first)["suggestions"][1]["status"] == "declined"


def test_same_date_takes_the_next_second(site):
    site.owner.post("/api/photos/change", json={"ids": [site.first, site.second], "date": SUMMER})
    names = {detail(site.owner, i)["name"] for i in (site.first, site.second)}
    assert names == {"19780701_000000_sc.jpg", "19780701_000001_sc.jpg"}
    site.owner.post("/api/photos/change", json={"ids": [site.second], "source": "HP Scan"})
    assert detail(site.owner, site.second)["name"] == "19780701_000000_hpscan.jpg"


def test_relatives_see_only_shared_albums(site):
    hidden = site.ids["19811225_091500_sc.jpg"]
    assert site.carol.get("/api/photos").json()["total"] == 2
    assert site.carol.get("/api/photos", params={"q": "19811225"}).json()["total"] == 0
    for path in (f"/api/photos/{hidden}", f"/api/photos/{hidden}/image", f"/api/photos/{hidden}/image?size=medium", f"/api/photos/{hidden}/image?size=large", f"/api/photos/{hidden}/image?size=full"):
        assert site.carol.get(path).status_code == 404
        assert site.client(None).get(path).status_code == 401
    assert suggest(site.carol, hidden, "comment", "hello").status_code == 404
    assert site.carol.get(f"/api/photos/{site.first}/image").status_code == 200
    dragged = site.owner.get(f"/api/photos/{site.first}/file/scan_0147.jpg?v=1")
    assert dragged.content == (site.library / "Undated/scan_0147.jpg").read_bytes()
    assert 'filename="scan_0147.jpg"' in dragged.headers["content-disposition"]
    library = site.carol.get("/api/library").json()
    assert library["all"] == 2 and "scan" not in library and "users" not in library["albums"][0]
    site.owner.patch(f"/api/albums/{site.album}", json={"users": [site.users["Ray"]]})
    assert site.carol.get("/api/photos").json()["total"] == 0
    assert site.ray.get("/api/photos").json()["total"] == 2


def test_relatives_cannot_do_the_owners_work(site):
    suggest(site.carol, site.first, "date", SUMMER)
    mine = detail(site.carol, site.first)["suggestions"][0]
    calls = [("post", f"/api/suggestions/{mine['id']}/decide", {"approve": True}),
             ("post", f"/api/photos/{site.first}/approve", {"ids": [mine["id"]]}),
             ("post", "/api/photos/change", {"ids": [site.first], "description": "x"}), ("post", "/api/undo", {"ids": [1]}),
             ("post", "/api/users", {"username": "x", "password": "long enough"}),
             ("patch", f"/api/albums/{site.album}", {"users": []}), ("patch", "/api/people/1", {"name": "x"}),
             ("post", "/api/scan", {}), ("post", f"/api/photos/{site.first}/path", {"value": SUMMER})]
    for method, path, body in calls:
        assert getattr(site.carol, method)(path, json=body).status_code == 403, path
    assert site.carol.get("/api/users").status_code == 403
    assert site.carol.delete(f"/api/albums/{site.album}").status_code == 403
    assert site.ray.delete(f"/api/suggestions/{mine['id']}").status_code == 404
    assert site.carol.delete(f"/api/suggestions/{mine['id']}").status_code == 200


def test_signing_in(site):
    assert site.client(None).post("/api/setup", json={"username": "Eve", "password": "long enough"}).status_code == 403
    assert TestClient(site.app).post("/api/scan").status_code == 403  # no header
    site.owner.patch(f"/api/users/{site.users['Carol']}", json={"active": False})
    assert site.carol.get("/api/photos").status_code == 401
    guest = site.client(None)
    for _ in range(10):
        assert guest.post("/api/login", json={"username": "ray", "password": "wrong guess"}).status_code == 401
    assert guest.post("/api/login", json={"username": "ray", "password": "long enough"}).status_code == 429
    assert site.ray.post("/api/password", json={"current": "nope", "new": "another one"}).status_code == 400
    assert site.ray.post("/api/password", json={"current": "long enough", "new": "another one"}).status_code == 200
    assert site.ray.get("/api/photos").status_code == 200


def test_sorting_and_people(site):
    names = lambda **q: [p["name"] for p in site.owner.get("/api/photos", params=q).json()["photos"]]
    assert names()[:2] == ["19660601_000000_sc.png", "19811225_091500_sc.jpg"]
    assert names(down=True)[:2] == ["19811225_091500_sc.jpg", "19660601_000000_sc.png"]  # undated stay last
    assert names(sort="name") == sorted(names())
    tag(site.app.state, site.first, "Jun")
    tag(site.app.state, site.second, "Jun", "June")
    people = {p["name"]: p["id"] for p in site.owner.get("/api/library").json()["people"]}
    joined = site.owner.patch(f"/api/people/{people['Jun']}", json={"name": "June"}).json()["id"]
    site.app.state.tasks.look()
    assert site.owner.get("/api/library").json()["people"] == [{"id": joined, "name": "June", "count": 2, "face": None, "born": None, "born_label": "",
                                                                     "died": None, "died_label": "", "family": [],
                                                                     "description": "", "links": [], "waiting": [], "answers": []}]
    assert tags(site.library / "Undated/scan_0147.jpg")["XMP-iptcExt:PersonInImage"] == "June"
    assert names(q="june", sort="name") == ["19660601_000000_sc.png", "scan_0147.jpg", "scan_0148.jpg"]  # a month too


def test_failed_write_changes_nothing(site, monkeypatch):
    def fail(*_, **__):
        raise metadata.MetadataError("disk full")
    monkeypatch.setattr(metadata, "write", fail)
    assert site.owner.post("/api/photos/change", json={"ids": [site.first], "date": SUMMER}).status_code == 400
    assert detail(site.owner, site.first)["folder"] == "Undated"
    assert (site.library / "Undated/scan_0147.jpg").exists()
    assert not [p for p in site.library.rglob("*") if p.is_file() and p.name.startswith(".")]


@pytest.mark.parametrize("ext", ["jpg", "png", "tif", "webp", "gif", "bmp", "heic"])
def test_formats(tmp_path, ext):
    make_photo(tmp_path / f"photos/a.{ext}", 9, size=(64, 48))
    app = create_app(Config(source=tmp_path / "photos", data=tmp_path / "data", scan_minutes=0))
    app.state.library.scan()
    c = TestClient(app, headers=HEADERS)
    c.post("/api/setup", json={"username": "k", "password": "long enough"})
    photo = c.get("/api/photos").json()["photos"][0]
    assert c.get(f"/api/photos/{photo['id']}/image?size=large").headers["content-type"] == "image/webp"
    done = c.post("/api/photos/change", json={"ids": [photo["id"]], "date": SUMMER, "description": "Café", "location": DAYTON})
    assert done.status_code == 200, done.text
    file = tmp_path / "data/library" / done.json()["path"]
    written = tags(metadata.sidecar(file) if ext == "bmp" else file)
    assert written["XMP-dc:Description"] == "Café"
    assert "1978:07:01 00:00:00" in (written.get("ExifIFD:DateTimeOriginal"), written.get("XMP-exif:DateTimeOriginal"))
    assert place_tags(metadata.sidecar(file) if ext == "bmp" else file) == (39.75895, -84.19161, None, "Dayton", "Ohio", "United States")
    Image.open(file).load()


def test_dates():
    assert dates.from_path("a/19780230_000000_sc.jpg") == (None, None)
    assert dates.from_path("a/19780203_101112_hp.jpg") == ({"k": "day", "y": 1978, "m": 2, "d": 3, "t": "10:11:12"}, "hp")
    assert dates.label(dates.clean({"k": "about", "y": "1977"})) == "About 1977"
    assert dates.moment(SUMMER) == datetime(1978, 7, 1)
    for bad in ({"k": "year", "y": 78}, {"k": "season", "y": 1978, "s": 5}, {"k": "day", "y": 1978, "m": 2, "d": 29}, None):
        with pytest.raises(dates.BadDate):
            dates.clean(bad)


def test_scan_goes_into_every_folder_and_says_what_it_found(tmp_path):
    source = tmp_path / "photos"
    library = create_app(Config(source=source, data=tmp_path / "data", scan_minutes=0)).state.library

    def scan():
        library.scan()
        assert library.status["error"] is None
        return library.status["added"], library.status["note"]

    assert "is missing" in scan()[1]
    source.mkdir()
    added, note = scan()
    assert added == 0 and "has no files in it" in note
    (source / "box").mkdir()
    (source / "box/notes.txt").write_text("x")
    assert "only other files (.txt)" in scan()[1]

    make_photo(source / "a/b/c/d/e/deep.JPG", 10)
    make_photo(source / "future.jpg", 100)
    os.utime(source / "future.jpg", (time.time() + 90_000,) * 2)
    make_photo(tmp_path / "elsewhere/linked.jpg", 200)
    (source / "link").symlink_to(tmp_path / "elsewhere")
    (source / "a/loop").symlink_to(source)
    added, note = scan()
    assert added == 3 and note.startswith("Found 3 photos")
    assert scan()[0] == 0


@pytest.mark.skipif(os.getuid() == 0, reason="root can open everything")
def test_scan_reports_what_it_may_not_open_and_retries(tmp_path):
    source = tmp_path / "photos"
    make_photo(source / "locked/one.jpg", 10)
    make_photo(source / "two.jpg", 200)
    library = create_app(Config(source=source, data=tmp_path / "data", scan_minutes=0)).state.library
    (source / "locked").chmod(0)
    (source / "two.jpg").chmod(0)
    library.scan()
    assert library.status["added"] == 0 and library.status["problems"] == 1
    assert "not allowed to open 1 folder: locked" in library.status["note"]
    source.chmod(0)
    library.scan()
    assert "not allowed to open the photo folder" in library.status["note"]
    source.chmod(0o755)
    (source / "locked").chmod(0o755)
    (source / "two.jpg").chmod(0o644)
    library.scan()
    assert library.status["added"] == 2 and library.status["problems"] == 0


@pytest.mark.parametrize("path, label", [
    ("1940s/1949/12/19491203-120100_p_sc_15alqpp3xg_d5-5.jpg", "December 3, 1949"),
    ("1950s/1958/12/19581200-120100_s_sc_14alqppbkt_d1-2.jpg", "December 1958"),
    ("1960s/19650701-120000_s_sc_14alqppbkt_d2-2.jpg", "July 1965"),
    ("1960s/1961/19610100-JAN1961S18NEW YEARS.jpg", "January 1961"),
    ("1960s/1962/19620000-01258_p_15alqpp3xg1256_r.jpg", "1962"),
    ("1950s/1958/00/1958-01235_p_15alqpp3xg1233_r.jpg", "1958"),
    ("1950s/1959/19590405.jpg", "April 5, 1959"),
    ("1960s/1961/jul1961.jpg", "July 1961"),
    ("1960s/1962/1962 - dec.jpg", "December 1962"),
    ("1960s/1960/JUN1960S3-1959PENCIL.jpg", "June 1960"),
    ("1960s/1960/19601399-x.jpg", "1960"),
    ("1950s/1954_1962/CANADA-10.jpg", "1954 to 1962"),
    ("1960s/1960_1962/SCANCAFE_ORDERS_1___2_000002.jpg", "1960 to 1962"),
    ("1960s/1963_1964/19650900-.jpg", "September 1965"),
    ("1960s/1964_1963/x.jpg", "1964"),
    ("1980s/1986/19860800-San_Diego/02226_p_16alqppwug2110.jpg", "August 1986"),
    ("1970s/1970-1973 - Manassas/SCANCAFE_ORDERS_1_&_2_001160.jpg", "1970 to 1973"),
    ("1970s/1970 - Kansas/SCANCAFE_ORDERS_1_&_2_001161.jpg", "1970"),
    ("1960s/1969/Holland_April_1969/SCANCAFE_ORDERS_1_&_2_000938.jpg", "April 1969"),
    ("1990s/1991/00/praying mantis/01010_p_16alqppwug0545.jpg", "1991"),
    ("1990s/1991/06/lake/01010_p_16alqppwug0545.jpg", "June 1991"),
    ("2000s/2003-07-05 at 18-08-00 NOT SCANCAFE.jpg", "July 5, 2003 at 18:08"),
    ("2000s/hammock 20040829?.jpg", "August 29, 2004"),
    ("1980s/ABROAD/10.jpg", ""),
    ("1990s/lake2.jpg", ""),
    ("orders/SCANCAFE_ORDERS_1___2_000002.jpg", ""),
    ("orders/20491203-1.jpg", ""),
])
def test_dates_in_hand_made_names(path, label):
    assert dates.label(dates.from_path(path)[0]) == label


def test_photos_already_imported_are_filed_again_unless_someone_changed_them(tmp_path, monkeypatch):
    source = tmp_path / "photos"
    for i in range(3):
        make_photo(source / f"1950s/19591227-120{i}00_s_sc_x_d1-2.jpg", 10 + 90 * i)
    app = create_app(Config(source=source, data=tmp_path / "data", scan_minutes=0))
    library, owner = app.state.library, TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    with monkeypatch.context() as old:
        old.setattr(dates, "from_path", lambda path: (None, None))
        library.scan()
    photos = owner.get("/api/photos").json()["photos"]
    assert all(p["name"].startswith("19591227-") and not p["date_label"] for p in photos)
    changed = next(p["id"] for p in photos if "-120000" in p["name"])
    owner.post("/api/photos/change", json={"ids": [changed], "date": SUMMER})

    library.scan()
    assert {p["name"]: p["date_label"] for p in owner.get("/api/photos").json()["photos"]} == {
        "19780701_000000_sc.jpg": "Summer 1978", "19591227_000000_sc.jpg": "December 27, 1959",
        "19591227_000001_sc.jpg": "December 27, 1959"}
    assert sorted(p.name for p in (tmp_path / "data/library").rglob("*.jpg")) == [
        "19591227_000000_sc.jpg", "19591227_000001_sc.jpg", "19780701_000000_sc.jpg"]


def test_year_ranges(tmp_path):
    source = tmp_path / "photos"
    make_photo(source / "1960_1962/a.jpg", 10)
    make_photo(source / "1960_1962/b.jpg", 100, ["-EXIF:DateTimeOriginal=1961:12:28 12:00:00"])
    make_photo(source / "1960_1962/c.jpg", 200, ["-EXIF:DateTimeOriginal=1975:05:06 10:00:00"])
    app = create_app(Config(source=source, data=tmp_path / "data", scan_minutes=0))
    owner = TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})

    def names():
        return {p["name"]: p["date_label"] for p in owner.get("/api/photos").json()["photos"]}

    expected = {"19600101_000000_sc.jpg": "1960 to 1962", "19600101_000001_sc.jpg": "1960 to 1962",
                "19611228_000000_sc.jpg": "December 28, 1961"}
    for _ in range(2):  # a second look must not make the date inside the file vaguer
        app.state.library.scan()
        assert names() == expected
    first = owner.get("/api/photos").json()["photos"][0]["id"]
    change = lambda to: owner.post("/api/photos/change", json={"ids": [first], "date": {"k": "range", "y": 1970, "to": to}})
    assert change(1970).status_code == 400
    assert change(1972).status_code == 200
    assert "Approximate date: 1970 to 1972" in str(tags(tmp_path / "data/library/1970/01/19700101_000000_sc.jpg"))


DAYTON = {"name": "", "lat": 39.75895, "lon": -84.19161}
HOUSE = {"name": "Grandma's house", "lat": 39.7, "lon": -84.2}
PLACE_TAGS = ("Composite:GPSPosition", "XMP-iptcCore:Location", "XMP-photoshop:City", "XMP-photoshop:State", "XMP-photoshop:Country")


def place_tags(path):
    out = subprocess.run(["exiftool", "-json", "-G1", "-n", path], capture_output=True, text=True, check=True).stdout
    found = json.loads(out)[0]
    lat, lon = map(float, found["Composite:GPSPosition"].split()) if "Composite:GPSPosition" in found else (None, None)
    return lat and round(lat, 5), lon and round(lon, 5), *(found.get(tag) for tag in PLACE_TAGS[1:])


def test_suggest_and_approve_a_place(site):
    file = site.library / "Undated/scan_0147.jpg"
    assert suggest(site.carol, site.first, "location", {"name": "x", "lat": 1, "lon": 2}).status_code == 200
    assert suggest(site.carol, site.first, "location", DAYTON).status_code == 200  # replaces the one before
    suggest(site.ray, site.first, "location", HOUSE)
    assert suggest(site.owner, site.first, "location", HOUSE).status_code == 404
    seen = detail(site.ray, site.first)
    assert [s["label"] for s in seen["suggestions"]] == ["Dayton, Ohio, United States", "Grandma's house"]
    assert seen["location"]["label"] == "Grandma's house" and place_tags(file) == (None,) * 6  # Ray sees his own
    assert detail(site.carol, site.first)["location"]["label"] == "Dayton, Ohio, United States" and detail(site.owner, site.first)["location"] is None
    assert site.owner.post(f"/api/photos/{site.first}/approve",
                           json={"ids": [s["id"] for s in seen["suggestions"]]}).status_code == 400
    change = decide(site.owner, seen["suggestions"][0]).json()["change"]
    assert place_tags(file) == (39.75895, -84.19161, None, "Dayton", "Ohio", "United States")
    assert [s["status"] for s in detail(site.owner, site.first)["suggestions"]] == ["approved", "declined"]

    second = site.owner.post("/api/photos/change", json={"ids": [site.first], "location": HOUSE}).json()["changes"]
    assert place_tags(file) == (39.7, -84.2, "Grandma's house", "Moraine", "Ohio", "United States")
    assert detail(site.owner, site.first)["location"]["pin"].startswith("Near ")
    assert site.owner.get("/api/library").json()["places"] == [{"name": "Grandma's house", "title": "Grandma's house", "address": "", "area": None, "also": [], "count": 1, "lat": 39.7, "lon": -84.2,
        "pin": "Near Moraine, Ohio, United States", "central": False}]
    assert site.owner.get("/api/photos", params={"view": "place", "value": "Grandma's house"}).json()["total"] == 1
    assert site.owner.get("/api/photos", params={"q": "grandma"}).json()["total"] == 1

    site.owner.post("/api/undo", json={"ids": second})
    assert place_tags(file)[3] == "Dayton"
    site.owner.post("/api/undo", json={"ids": [change]})
    assert place_tags(file) == (None,) * 6
    assert [s["status"] for s in detail(site.owner, site.first)["suggestions"]] == ["pending", "pending"]


@pytest.mark.parametrize("bad", [
    "Dayton", {}, {"name": " "}, {"lat": 91, "lon": 0}, {"lat": 1}, {"lat": "nan", "lon": 1}, {"lat": [], "lon": 1},
    {"name": "x" * 201}])
def test_places_that_make_no_sense_are_refused(site, bad):
    assert suggest(site.carol, site.first, "location", bad).status_code == 400


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_typed_coordinates():
    """What the place field takes for coordinates."""
    script = (Path(main.__file__).parent / "static/app.js").read_text()
    code = script[script.index("function coordinates("):script.index("const OFF_MAP")]
    spot, west = {"lat": 39.758944, "lon": -84.191611}, {"lat": 39.75895, "lon": -84.19161}
    wanted = {
        "39.75895, -84.19161": west, "39.75895 -84.19161": west, "(39.75895, -84.19161)": west, "39.75895° N, 84.19161° W": west,
        "39.75895N 84.19161W": west, "N39.75895 W84.19161": west, "84.19161 W, 39.75895 N": west, "39.75895°, −84.19161°": west,
        "39.75895° -84.19161°": west, "Lat: 39.75895, Long: -84.19161": west, "Latitude 39.75895 Longitude -84.19161": west,
        "39°45'32.2\"N 84°11'29.8\"W": spot, "39°45′32.2″N, 84°11′29.8″W": spot, "39° 45' 32.2'' N 84° 11' 29.8'' W": spot,
        "39°45’32.2”N84°11’29.8”W": spot, "39 45 32.2 N 84 11 29.8 W": spot, "39°45'32.2\" -84°11'29.8\"": spot,
        "39 45 32.2, -84 11 29.8": spot, "N 39° 45.537' W 84° 11.497'": {"lat": 39.75895, "lon": -84.191617},
        "33.85 S 151.21 E": {"lat": -33.85, "lon": 151.21}, "-0.5, 0.25": {"lat": -.5, "lon": .25}, "0, 0": {"lat": 0, "lon": 0},
        "95.1, 20": False, "39.7, 181.5": False, "39°75'N 84°11'W": None, "39.7 N, 84.1 N": None, "100 N 200 W": None,
        "39.75895": None, "": None, "Dayton, Ohio": None, "412 Maple St, Dayton, Ohio 45402": None, "45402": None, "1 Elm": None,
        "221b Baker St": None, "100 N 200 W, Provo": None, "Highway 61, Exit 5": None, "1978-07-01": None,
    }
    code += f"console.log(JSON.stringify({json.dumps(list(wanted))}.map(coordinates)))"
    found = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    assert dict(zip(wanted, found)) == wanted


def test_place_search(site):
    def names(client, q):
        return [p["label"] for p in client.get("/api/places", params={"q": q}).json()]

    assert names(site.carol, "dayton")[0] == "Dayton, Ohio, United States"
    for q in ("dayton oh", "Dayton, Ohio", "dayton, oh, united states"):
        assert names(site.carol, q) == ["Dayton, Ohio, United States"]
    assert names(site.carol, "zurich")[0] == "Zürich, Zurich, Switzerland"
    assert names(site.carol, "st louis mo")[0] == "St. Louis, Missouri, United States"
    assert names(site.carol, "") == names(site.carol, ",") == names(site.carol, "(.*") == []
    assert site.client(None).get("/api/places", params={"q": "dayton"}).status_code == 401
    # A name used before is offered, but only to people who can see a photo that has it.
    hidden = site.ids["19811225_091500_sc.jpg"]
    site.owner.post("/api/photos/change", json={"ids": [hidden], "location": HOUSE})
    assert names(site.owner, "grandmas") == ["Grandma's house"] and names(site.carol, "grandmas") == []
    assert places.pin_label({"lat": 0.0, "lon": -140.0}) == "0.0, -140.0"


def test_places_in_files_are_read_and_kept(tmp_path):
    source = tmp_path / "photos"
    gps = ["-EXIF:GPSLatitude=33.85", "-EXIF:GPSLatitudeRef=S", "-EXIF:GPSLongitude=151.21", "-EXIF:GPSLongitudeRef=E",
           "-EXIF:GPSAltitude=12"]
    make_photo(source / "gps.jpg", 10, gps)
    make_photo(source / "xmp.jpg", 60, ["-XMP-exif:GPSLatitude=-33.85", "-XMP-exif:GPSLongitude=151.21"])
    make_photo(source / "zero.jpg", 110, ["-EXIF:GPSLatitude=0", "-EXIF:GPSLatitudeRef=N", "-EXIF:GPSLongitude=0", "-EXIF:GPSLongitudeRef=E"])
    make_photo(source / "iptc.jpg", 160, ["-IPTC:City=Dayton", "-IPTC:Province-State=Ohio"])
    make_photo(source / "plain.jpg", 210)
    config = Config(source=source, data=tmp_path / "data", scan_minutes=0)
    app = create_app(config)
    app.state.library.scan()
    owner = TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    ids = {p["name"]: p["id"] for p in owner.get("/api/photos").json()["photos"]}
    pins = {name: detail(owner, i)["location"] for name, i in ids.items()}
    assert [(pins[n]["lat"], pins[n]["lon"]) for n in ("gps.jpg", "xmp.jpg")] == [(-33.85, 151.21)] * 2
    assert "Australia" in pins["gps.jpg"]["label"]
    assert pins["iptc.jpg"]["label"] == "Dayton, Ohio" and pins["zero.jpg"] is pins["plain.jpg"] is None

    # Changing something else leaves the file's own GPS details as they were.
    owner.post("/api/photos/change", json={"ids": [ids["gps.jpg"]], "description": "Harbour"})
    assert tags(tmp_path / "data/library/Undated/gps.jpg")["GPS:GPSAltitude"] == "12 m"
    owner.post("/api/photos/change", json={"ids": [ids["iptc.jpg"]], "location": HOUSE})
    assert "IPTC:City" not in tags(tmp_path / "data/library/Undated/iptc.jpg")
    owner.post("/api/photos/change", json={"ids": [ids["gps.jpg"]], "clear_location": True})
    assert not [t for t in tags(tmp_path / "data/library/Undated/gps.jpg") if "GPSL" in t or "GPSA" in t]


def test_a_library_from_before_places_is_brought_up_to_date(site):
    """The database as the first version made it, with photos that have a place nobody has read yet."""
    suggest(site.carol, site.first, "person", "The dock", add_face(site.app.state, site.first))
    pin = ["-EXIF:GPSLatitude=39.7", "-EXIF:GPSLatitudeRef=N", "-EXIF:GPSLongitude=84.2", "-EXIF:GPSLongitudeRef=W"]
    for name in ("scan_0147.jpg", "scan_0148.jpg"):
        subprocess.run(["exiftool", "-q", "-overwrite_original", *pin, site.library / "Undated" / name], check=True)
    con = sqlite3.connect(site.data / "photocollab.db")
    made = con.execute("SELECT sql FROM sqlite_master WHERE name = 'suggestions'").fetchone()[0]
    old = made.replace("kind TEXT NOT NULL,", "kind TEXT NOT NULL CHECK (kind IN ('date', 'person', 'comment')),")
    assert old != made
    con.executescript(f"""DROP INDEX photos_location;
        ALTER TABLE photos DROP COLUMN location; ALTER TABLE photos DROP COLUMN location_label;
        ALTER TABLE photos DROP COLUMN location_checked;
        CREATE TABLE kept AS SELECT * FROM suggestions; DROP TABLE suggestions; {old};
        INSERT INTO suggestions SELECT * FROM kept; DROP TABLE kept;""")
    con.close()

    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    create_app(Config(source=site.source, data=site.data, scan_minutes=0))  # a second start changes nothing more
    owner, carol = TestClient(app, headers=HEADERS), TestClient(app, headers=HEADERS)
    owner.post("/api/login", json={"username": "Owner", "password": "long enough"})
    carol.post("/api/login", json={"username": "Carol", "password": "long enough"})
    assert detail(owner, site.first)["suggestions"][0]["label"] == "The dock"
    assert suggest(carol, site.first, "location", DAYTON).status_code == 200

    # Changed before the scan has read its place, and undone: the place in the file must come back.
    change = owner.post("/api/photos/change", json={"ids": [site.first], "location": DAYTON}).json()["changes"]
    owner.post("/api/undo", json={"ids": change})
    assert place_tags(site.library / "Undated/scan_0147.jpg")[:2] == (39.7, -84.2)
    modified = detail(owner, site.second)["modified_at"]
    assert detail(owner, site.second)["location"] is None
    app.state.library.scan()
    after = detail(owner, site.second)
    assert (after["location"]["lat"], after["location"]["lon"]) == (39.7, -84.2) and after["modified_at"] == modified


@pytest.mark.parametrize("name, inside, label", [
    ("dad 19970117 00432_p.jpg", "1997:01:17 18:20:00", "January 17, 1997 at 18:20"),
    ("19591227-120100_s_sc.jpg", "1959:12:27 12:01:00", "December 27, 1959"),
    ("19581200-120100_s_sc.jpg", "1958:12:01 12:01:00", "December 1958"),
    ("19581200-120100_s_sc.jpg", "1958:12:25 12:01:00", "December 25, 1958"),
    ("19581200-120100_s_sc.jpg", "1961:12:25 09:01:00", "December 1958"),
    ("1960/a.jpg", "1960:06:01 12:00:00", "June 1960"),
    ("1960/a.jpg", "1960:01:01 00:00:00", "1960"),
    ("a.jpg", "2011:05:06 10:00:00", ""),
    ("19581200-1.jpg", "not a date", "December 1958"),
])
def test_date_inside_the_file_only_adds_detail(tmp_path, name, inside, label):
    library = create_app(Config(source=tmp_path, data=tmp_path / "data", scan_minutes=0)).state.library
    assert dates.label(library._guess_date(name, {"DateTimeOriginal": inside})[0]) == label


@pytest.mark.parametrize("lat, lon, title, city", [
    (39.759, -84.19, "Ohio", "Columbus"), (43.7, -79.4, "Ontario", "Montréal"), (-33.85, 151.21, "New South Wales", "Canberra"),
    (48.853, 2.349, "France", "London"), (24.55, -81.78, "Florida", "Miami"), (-18.14, 178.44, "Fiji", "Labasa"),
    (0, -140, "", None), (90, 0, "", None), (-90, 180, "Antarctica", None), (65, -180, "Russia", None)])
def test_maps_show_the_region_around_a_place(lat, lon, title, city):
    drawn = maps.draw(lat, lon)
    assert drawn["title"] == title and bool(drawn["here"]) == bool(title)
    assert city is None or city in [c["name"] for c in drawn["cities"]]
    assert 0 <= drawn["pin"]["x"] <= drawn["width"] and 0 <= drawn["pin"]["y"] <= drawn["height"]


def test_places_have_a_pin_for_their_map(site):
    hidden = site.ids["19811225_091500_sc.jpg"]
    for photo, place in ((site.first, HOUSE), (site.second, {**HOUSE, "lat": None, "lon": None}), (hidden, {**HOUSE, "lat": 41})):
        assert site.owner.post("/api/photos/change", json={"ids": [photo], "location": place}).status_code == 200
    seen = {"name": "Grandma's house", "title": "Grandma's house", "address": "", "area": None, "also": [], "count": 2, "lat": 39.7, "lon": -84.2,
        "pin": "Near Moraine, Ohio, United States", "central": False}
    assert site.carol.get("/api/library").json()["places"] == [seen]  # nothing of the photo that is not shared
    assert site.owner.get("/api/library").json()["places"][0]["count"] == 3
    drawn = site.carol.get("/api/places/map", params={"lat": 39.7, "lon": -84.2})
    assert drawn.json()["title"] == "Ohio" and "max-age" in drawn.headers["cache-control"]
    assert site.carol.get("/api/places/map", params={"lat": 99, "lon": 0}).status_code == 400
    assert site.carol.get("/api/places/map", params={"lat": "nan", "lon": 0}).status_code == 400
    assert site.client(None).get("/api/places/map", params={"lat": 1, "lon": 1}).status_code == 401


def test_places_used_before_are_offered_again(site):
    hidden = site.ids["19811225_091500_sc.jpg"]
    near = {"name": "", "lat": 39.7, "lon": -84.2}
    cabin = {"name": "Lake cabin", "lat": None, "lon": None}
    for photo, place in ((hidden, HOUSE), (site.first, DAYTON), (site.second, near), (site.second, cabin)):
        site.owner.post("/api/photos/change", json={"ids": [photo], "location": place})

    def found(client, q=""):
        return [(p["label"], p.get("used")) for p in client.get("/api/places", params={"q": q}).json()]

    dayton = ("Dayton, Ohio, United States", 1)
    assert found(site.owner) == [("Lake cabin", 1), dayton, ("Grandma's house", 1)]  # the latest first
    assert found(site.carol) == [("Lake cabin", 1), dayton]  # but not from a photo that is not shared
    assert found(site.owner, "house grandmas") == [("Grandma's house", 1)] and found(site.carol, "house") == [
        p for p in found(site.carol, "house") if p[1] is None]
    assert found(site.owner, "dayton, ohio") == [dayton]  # not a second time as a town
    house = site.owner.get("/api/places", params={"q": "grandma"}).json()[0]
    assert {key: house[key] for key in HOUSE} == HOUSE
    # Pins that read the same are one choice.
    site.owner.post("/api/photos/change", json={"ids": [site.first], "location": near})
    site.owner.post("/api/photos/change", json={"ids": [site.second], "location": {**near, "lat": 39.701}})
    assert [used for label, used in found(site.carol) if label.startswith("Near ")] == [2]


OSM = [{"lat": "39.7601", "lon": "-84.1911", "category": "building", "display_name": "412, Maple Street, Dayton, Ohio",
        "address": {"house_number": "412", "road": "Maple Street", "city": "Dayton", "state": "Ohio", "country": "United States"}}]
CENSUS = {"result": {"addressMatches": [{"matchedAddress": "412 MAPLE ST, DAYTON, OH, 45402",
                                         "coordinates": {"x": -84.19123, "y": 39.76012},
                                         "addressComponents": {"city": "OAKWOOD", "state": "OH"}}]}}


@pytest.fixture
def online(monkeypatch):
    """Stands in for the two services. Set what they answer; `asked` has what they were sent."""
    services = SimpleNamespace(osm=[], census={"result": {"addressMatches": []}}, asked=[])

    def fetch(service, /, **values):
        census = "census.gov" in service
        services.asked.append(("census" if census else "osm", values.get("address") or values.get("q")))
        answer = services.census if census else services.osm
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(addresses, "fetch", fetch)
    monkeypatch.setattr(addresses, "PAUSE", 0)
    return services


def test_asking_a_service(monkeypatch):
    def answer(request, timeout):
        assert request.full_url == "https://example.org/find?address=1+Elm+St%2C+Dayton&format=json"
        assert request.get_header("User-agent").startswith("PhotoCollab/") and timeout < 30
        return io.BytesIO(b'{"found": 1}')
    monkeypatch.setattr("urllib.request.urlopen", answer)
    assert addresses.fetch("https://example.org/find", address="1 Elm St, Dayton", format="json") == {"found": 1}


def find_address(client, text="412 Maple St, Dayton, OH 45402", **more):
    answer = client.post("/api/places/address", json={"text": text, **more}).json()
    return [(c["how"], c["lat"], c["lon"]) for c in answer["choices"]], answer["problem"]


def test_an_address_gets_an_exact_pin(site, online):
    online.osm, online.census = OSM, CENSUS
    assert find_address(site.owner) == ([("house", 39.7601, -84.1911)], None)
    assert online.asked == [("osm", "412 Maple St, Dayton, OH 45402")]  # nothing else is asked or sent
    assert find_address(site.carol)[0][0][0] == "house" and len(online.asked) == 1  # remembered
    site.owner.patch(f"/api/users/{site.users['Ray']}", json={"can_suggest": False})
    assert site.ray.post("/api/places/address", json={"text": "1 Elm St"}).status_code == 403
    assert site.client(None).post("/api/places/address", json={"text": "1 Elm St"}).status_code == 401
    assert site.owner.post("/api/places/address", json={"text": " "}).status_code == 400


def test_the_town_of_a_place_is_written_from_its_address_or_pin(site, online):
    file = site.library / "Undated/scan_0147.jpg"

    def written(**place):
        assert site.owner.post("/api/photos/change", json={"ids": [site.first], "location": {"name": "Home", **place}}).status_code == 200
        return place_tags(file)[3:]
    online.osm = [{**OSM[0], "address": {**OSM[0]["address"], "city": "Kettering"}}]  # what the address says, not the closest town
    [found] = site.owner.post("/api/places/address", json={"text": "412 Maple St"}).json()["choices"]
    assert written(address=found["name"], **{key: found[key] for key in ("lat", "lon", "area")}) == ("Kettering", "Ohio", "United States")
    online.osm, online.census = [], CENSUS
    [found] = site.owner.post("/api/places/address", json={"text": "412 Maple St, Dayton, Ohio"}).json()["choices"]
    assert found["area"] == {"town": "Oakwood", "region": "Ohio", "country": "United States"}
    assert written(lat=39.76, lon=-84.19) == ("Dayton", "Ohio", "United States")
    assert written(lat=44.6, lon=-110.5) == (None, "Wyoming", "United States")  # far from any town
    assert written(lat=39.1, lon=-84.52) == ("Cincinnati", "Ohio", "United States")
    assert written(lat=39.0925, lon=-84.514) == ("Covington", "Kentucky", "United States")  # across the river
    assert written(lat=-25, lon=130) == (None, "Northern Territory", "Australia")
    assert written(lat=0, lon=-140) == (None, None, None)
    assert written(lat=None, lon=None) == (None, None, None)


def test_the_other_ways_to_find_an_address(site, online):
    street = {**OSM[0], "category": "highway", "address": {k: v for k, v in OSM[0]["address"].items() if k != "house_number"}}
    town = ([("town", 39.75895, -84.19161)], "The address could not be found.")
    online.osm, online.census = [street, street], CENSUS
    assert find_address(site.owner) == ([("estimated", 39.76012, -84.19123)], None)
    online.census = {"result": {"addressMatches": []}}
    assert find_address(site.owner, "413 Maple St, Dayton, OH") == ([("street", 39.7601, -84.1911)], None)  # once
    online.osm = [{**OSM[0], "lat": "30.05", "lon": "-94.88"}]  # in Dayton, Texas
    assert find_address(site.owner, "412 Maple Street, Dayton, OH") == town
    online.osm = [{"lat": "39.7", "lon": "-84.1", "category": "place", "display_name": "Dayton", "address": {"city": "Dayton"}}]
    assert find_address(site.owner, "9 Gone St, Dayton, OH") == town  # only the town is no answer for a house number
    online.osm, online.asked[:] = [], []
    assert find_address(site.owner, "Hauptstr. 5, 10115 Berlin, Germany")[0][0][0] == "town"
    assert [service for service, _ in online.asked] == ["osm"]  # the Census Bureau only knows the United States
    many, problem = find_address(site.owner, "9 Gone St, Dayton")
    assert len(many) == 8 and many[0] == ("town", 39.75895, -84.19161)
    assert find_address(site.owner, "9 Gone St, Nowhereville")[0] == [("none", None, None)]


def test_addresses_without_the_online_services(site, online):
    online.osm = online.census = OSError("no network")
    town = [("town", 39.75895, -84.19161)]
    assert find_address(site.owner) == (town, "The address lookup could not be reached.")
    online.osm = {"error": "something else"}  # an answer that makes no sense
    assert find_address(site.owner)[0] == town
    online.census = CENSUS  # it is asked again, as failures are not remembered
    assert find_address(site.owner)[0][0][0] == "estimated"
    online.asked.clear()
    assert find_address(site.owner, "Miller farm, Dayton, Ohio", online=False) == (town, None)
    off = TestClient(create_app(Config(source=site.source, data=site.data, scan_minutes=0, address_lookup="off")), headers=HEADERS)
    off.post("/api/login", json={"username": "owner", "password": "long enough"})
    assert find_address(off) == (town, "Looking up addresses is turned off.") and not online.asked
    assert not off.get("/api/library").json()["lookup"] and site.owner.get("/api/library").json()["lookup"]


@pytest.mark.parametrize("address, town", [
    ("412 maple st dayton oh 45402", "Dayton, Ohio"), ("5 Dayton Street, Springfield, Ohio", "Springfield, Ohio"),
    ("12 Main St Apt 4, St. Louis, MO, USA", "St. Louis, Missouri"), ("9 Elm, New York, NY", "New York City, New York"),
    ("1600 Pennsylvania Ave NW, Washington, DC 20500", "Washington, District of Columbia"),
    ("300 King St W, Toronto, ON M5V 1J5, Canada", "Toronto, Ontario"), ("10 Downing Street, London SW1A 2AA, UK", "London, England"),
    ("15 Rue de Rivoli, 75001 Paris, France", "Paris, Ile-de-France"), ("412 Maple St", None), ("2 A St, Nowheretown, Canada", None),
    ("8 Oak St, Nowhereville, Ohio", None), ("Grandma's house", None)])
def test_the_town_of_an_address(address, town):
    found = places.towns_in(address)
    assert (f"{found[0]['town']}, {found[0]['region']}" if found else None) == town


def spots(client):
    return [(p["name"], p["also"], p["count"]) for p in client.get("/api/library").json()["places"]]


def photos_at(client, name):
    found = {p["id"] for p in client.get("/api/photos", params={"view": "place", "value": name}).json()["photos"]}
    assert found == set(client.get("/api/places/photos", params={"name": name}).json())
    return found


def test_pins_at_the_same_spot_are_one_place(site):
    def put(photo_id, **place):
        assert site.owner.post("/api/photos/change", json={"ids": [photo_id], "location": {"name": "", **place}}).status_code == 200
    third, fourth, *_ = [i for name, i in sorted(site.ids.items()) if i not in (site.first, site.second)]
    fifth = max(i for i in site.ids.values() if i not in (site.first, site.second, third, fourth))
    put(site.first, name="12 Elm St", lat=39.7000, lon=-84.2)
    put(third, name="12 Elm St", lat=39.7000, lon=-84.2)
    put(site.second, lat=39.7004, lon=-84.2)  # 45 metres away, without a name
    put(fourth, name="Grandma's house", lat=39.6996, lon=-84.2)
    put(fifth, lat=39.72, lon=-84.2)  # 2 kilometres away
    before = {p: detail(site.owner, p)["location"] for p in site.ids.values()}
    near = before[fifth]["label"]
    assert spots(site.owner) == [("12 Elm St", ["Grandma's house"], 4), (near, [], 1)]
    assert photos_at(site.owner, "12 Elm St") == photos_at(site.owner, "Grandma's house") == {site.first, site.second, third, fourth}
    assert photos_at(site.owner, near) == {fifth} and photos_at(site.owner, "Elsewhere") == set()
    assert spots(site.carol) == [("12 Elm St", [], 2)]  # not the name on a photo that is not shared
    assert photos_at(site.carol, "Grandma's house") == set()
    assert before == {p: detail(site.owner, p)["location"] for p in site.ids.values()}  # only shown as one

    ids = site.owner.get("/api/places/photos", params={"name": "12 Elm St"}).json()
    done = site.owner.post("/api/photos/change", json={"ids": ids, "place_name": "Elm Street"}).json()
    assert spots(site.owner) == [("Elm Street", [], 4), (near, [], 1)]
    assert detail(site.owner, site.second)["location"]["lat"] == 39.7004  # each keeps its pin
    assert site.carol.post("/api/photos/change", json={"ids": ids, "place_name": "Mine"}).status_code == 403
    site.owner.post("/api/undo", json={"ids": done["changes"]})
    assert spots(site.owner)[0] == ("12 Elm St", ["Grandma's house"], 4)
    site.owner.post("/api/photos/change", json={"ids": [fifth], "clear_location": True})
    assert site.owner.post("/api/photos/change", json={"ids": [fifth], "place_name": "Nowhere"}).json()["changes"] == []


def test_what_is_not_one_place():
    def names(*used):
        return [(p["name"], p["also"]) for p in places.together([(json.dumps(place), places.label(place), 1) for place in used])]
    middle = {"lat": DAYTON["lat"], "lon": DAYTON["lon"]}  # where addresses go that are not found
    assert len(names(DAYTON, {"name": "1 Elm St", **middle}, {"name": "9 Oak St", **middle})) == 3
    chain = [{"name": name, "lat": round(39.7 + step * .0008, 4), "lon": -84.2} for step, name in enumerate("abcde")]  # 89 metres each
    assert names(*chain) == [("a", ["b"]), ("c", ["d"]), ("e", [])]
    lake = {"name": "The lake", "lat": None, "lon": None}
    assert names(lake, {**lake, "lat": 40, "lon": -84}, {**lake, "name": "Lake"}) == [("Lake", []), ("The lake", [])]


def test_a_place_has_an_address_beside_its_name(site):
    def put(**place):
        return site.owner.post("/api/photos/change", json={"ids": ids, "location": place})
    ids = [site.first, site.second]
    address = "12 Elm St, Dayton, Ohio"
    assert put(name="", address=f"  {address} ", lat=39.7, lon=-84.2).status_code == 200
    place = detail(site.owner, site.first)["location"]
    assert (place["label"], place["name"], place["address"]) == (address, "", address)
    assert spots(site.owner) == [(address, [], 2)]

    def tags():
        out = subprocess.run(["exiftool", "-json", "-struct", "-n", "-LocationCreated", "-Location", "-GPSLatitude", "-GPSLongitude",
                              site.library / "Undated/scan_0147.jpg"], capture_output=True, text=True, check=True).stdout
        found = json.loads(out)[0]
        [created] = found["LocationCreated"]
        return found["Location"], created.get("LocationName"), created.get("Sublocation"), found["GPSLatitude"], found["GPSLongitude"]
    assert tags() == (address, None, address, 39.7, -84.2)
    done = site.owner.post("/api/photos/change", json={"ids": ids, "place_name": "Grandma's house"}).json()["changes"]
    place = detail(site.owner, site.first)["location"]
    assert (place["label"], place["address"], place["lat"]) == ("Grandma's house", address, 39.7)
    assert tags() == ("Grandma's house", "Grandma's house", address, 39.7, -84.2)
    shown = site.owner.get("/api/library").json()["places"]
    assert [(p["name"], p["title"], p["address"]) for p in shown] == [("Grandma's house", "Grandma's house", address)]
    assert site.owner.get("/api/places", params={"q": "12 elm"}).json()[0]["name"] == "Grandma's house"
    assert site.owner.get("/api/photos", params={"q": "12 Elm"}).json()["total"] == 2
    moved = put(name="Grandma's house", address="14 Oak St", lat=40, lon=-85).json()["changes"]  # a new address moves the pin in the file
    assert tags() == ("Grandma's house", "Grandma's house", "14 Oak St", 40, -85)
    site.owner.post("/api/undo", json={"ids": moved})
    site.owner.post("/api/undo", json={"ids": done})
    assert tags() == (address, None, address, 39.7, -84.2)
    assert put(name="", address="1 Lost Rd", lat=None, lon=None).status_code == 200
    assert spots(site.owner) == [("1 Lost Rd", [], 2)]
    assert put(name="", address="x" * 201, lat=1, lon=1).status_code == 400


def test_the_map_to_put_pins_on(site):
    def shown(**settings):
        client = TestClient(create_app(Config(source=site.source, data=site.data, scan_minutes=0, **settings)), headers=HEADERS)
        client.post("/api/login", json={"username": "Owner", "password": "long enough"})
        return client.get("/api/library").json()["map"], client.get("/").headers["content-security-policy"]
    map_, policy = shown()
    assert map_ == {"tiles": "https://tile.openstreetmap.org/{z}/{x}/{y}.png"} and "blob: data: https://tile.openstreetmap.org;" in policy
    assert shown(map_tiles="http://maps.lan:81/{z}/{x}/{y}.png")[1].count("http://maps.lan:81;") == 1
    plain = "default-src 'self'; img-src 'self' blob: data:; frame-ancestors 'none'"
    assert shown(map_tiles="off", google_maps_key="abc-1_2") == (None, plain)
    assert shown(google_maps_key="abc-1_2") == (
        {"google": "abc-1_2"}, plain.replace("frame-anc", "frame-src 'self' https://www.google.com; frame-anc"))  # its scripts only run in the page with the map
    google = TestClient(create_app(Config(source=site.source, data=site.data, scan_minutes=0, google_maps_key="abc-1_2")))
    page = google.get("/google-map.html").headers
    assert "https://*.googleapis.com" in page["content-security-policy"] and "frame-ancestors 'self'" in page["content-security-policy"]
    assert page["x-frame-options"] == "SAMEORIGIN" and google.get("/").headers["x-frame-options"] == "DENY"
    assert site.owner.get("/google-map.html").headers["x-frame-options"] == "DENY"  # without a key
    for wrong in ({"map_tiles": "tiles; script-src *"}, {"google_maps_key": "a b"}):
        with pytest.raises(ValueError):
            create_app(Config(source=site.source, data=site.data, scan_minutes=0, **wrong))
    assert site.owner.get("/leaflet/leaflet.js").status_code == 200


def test_a_name_goes_before_an_address():
    used = [({"name": "", "address": "12 Elm St", "lat": 39.7, "lon": -84.2}, 9), ({"name": "Home", "lat": 39.7, "lon": -84.2}, 1)]
    [place] = places.together([(json.dumps(one), places.label(one), count) for one, count in used])
    assert (place["name"], place["also"], place["count"]) == ("Home", ["12 Elm St"], 10)


def test_removing_places(site):
    file = site.library / "Undated/scan_0147.jpg"
    originals = {p: p.read_bytes() for p in site.source.rglob("*") if p.is_file()}
    third = site.ids["19811225_091500_sc.jpg"]
    site.owner.post("/api/photos/change", json={"ids": [site.first, site.second], "location": HOUSE})
    placed = place_tags(file)
    untouched = detail(site.owner, third)["modified_at"]
    done = site.owner.post("/api/photos/change", json={"ids": [site.first, site.second, third], "clear_location": True}).json()
    assert len(done["changes"]) == 2 and detail(site.owner, third)["modified_at"] == untouched  # it had no place
    assert place_tags(file) == (None,) * 6 and site.owner.get("/api/library").json()["places"] == []
    assert originals == {p: p.read_bytes() for p in site.source.rglob("*") if p.is_file()}
    site.app.state.library.scan()  # neither a scan nor a restart brings it back
    again = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    again.state.library.scan()
    assert detail(site.owner, site.first)["location"] is None
    site.owner.post("/api/undo", json={"ids": done["changes"]})
    assert detail(site.owner, site.first)["location"]["label"] == HOUSE["name"] and place_tags(file) == placed


def test_a_place_that_came_with_the_photo_stays_removed(tmp_path):
    source = tmp_path / "photos"
    make_photo(source / "a.jpg", 1, ["-EXIF:GPSLatitude=39.7", "-EXIF:GPSLatitudeRef=N", "-EXIF:GPSLongitude=84.2",
                                     "-EXIF:GPSLongitudeRef=W", "-IPTC:City=Dayton", "-XMP-iptcCore:Location=The lake"])
    config = Config(source=source, data=tmp_path / "data", scan_minutes=0)
    app = create_app(config)
    app.state.library.scan()
    owner = TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    photo_id = owner.get("/api/photos").json()["photos"][0]["id"]
    assert detail(owner, photo_id)["location"]
    owner.post("/api/photos/change", json={"ids": [photo_id], "clear_location": True})
    create_app(config).state.library.scan()
    assert detail(owner, photo_id)["location"] is None
    file = tmp_path / "data/library/Undated/a.jpg"
    assert metadata.location(metadata.read([file])[str(file)]) is None


def test_a_relative_suggests_removing_a_place(site):
    assert suggest(site.carol, site.first, "location", None).status_code == 400  # there is none
    assert suggest(site.carol, site.first, "date", None).status_code == 400
    site.owner.post("/api/photos/change", json={"ids": [site.first], "location": HOUSE})
    assert suggest(site.carol, site.first, "location", DAYTON).status_code == 200
    assert suggest(site.carol, site.first, "location", None).status_code == 200  # replaces the one before
    [wish] = detail(site.owner, site.first)["suggestions"]
    assert wish["value"] is None and detail(site.ray, site.first)["location"] and not detail(site.carol, site.first)["location"]
    done = decide(site.owner, wish).json()
    after = detail(site.owner, site.first)
    assert after["location"] is None and after["suggestions"][0]["status"] == "approved"
    site.owner.post("/api/undo", json={"ids": [done["change"]]})
    assert detail(site.owner, site.first)["location"]["label"] == HOUSE["name"]
    decide(site.owner, wish, approve=False)
    assert detail(site.owner, site.first)["location"]
    suggest(site.ray, site.first, "location", None)
    suggest(site.carol, site.first, "location", DAYTON)
    site.owner.post("/api/photos/change", json={"ids": [site.first], "clear_location": True})
    assert [s["status"] for s in detail(site.owner, site.first)["suggestions"]] == ["declined", "declined", "pending"]
    site.owner.patch(f"/api/users/{site.users['Ray']}", json={"can_suggest": False})
    assert suggest(site.ray, site.second, "location", None).status_code == 403


def test_flipping_through_the_photos_of_a_place(site):
    hidden = site.ids["19811225_091500_sc.jpg"]
    site.owner.post("/api/photos/change", json={"ids": [site.first, site.second, hidden], "location": HOUSE})
    site.owner.post("/api/photos/change", json={"ids": [site.second], "date": SUMMER})

    def of(client, name=HOUSE["name"]):
        return client.get("/api/places/photos", params={"name": name}).json()

    assert of(site.owner) == [site.second, hidden, site.first]  # the undated one is last
    assert of(site.carol) == [site.second, site.first]  # without the one that is not shared
    assert of(site.owner, "Elsewhere") == []
    assert site.client(None).get("/api/places/photos", params={"name": HOUSE["name"]}).status_code == 401


def test_photos_without_a_place(site):
    def missing(client):
        return [(g["key"], g["count"]) for g in client.get("/api/places/missing").json()]

    def group(client, key):
        found = client.get("/api/photos", params={"view": "unplaced", "value": key}).json()
        return {p["id"] for p in found["photos"]}

    assert missing(site.owner) == [("box2/", 2), ("1966/06/", 1), ("1981/12/", 1), ("copy/", 1)]
    assert group(site.owner, "box2/") == {site.first, site.second}
    assert missing(site.carol) == [("", 2)] and group(site.carol, "") == {site.first, site.second}
    assert group(site.carol, "box2/") == group(site.carol, "copy/") == set()  # folders are the owner's

    def together(client):
        return {p["id"] for p in client.get("/api/photos", params={"view": "placeless"}).json()["photos"]}
    assert together(site.owner) == set(site.ids.values()) and together(site.carol) == {site.first, site.second}
    site.owner.post("/api/photos/change", json={"ids": [site.first], "location": DAYTON})
    site.owner.post("/api/photos/change", json={"ids": [site.second], "date": SUMMER})
    assert together(site.owner) == set(site.ids.values()) - {site.first} and together(site.carol) == {site.second}
    assert missing(site.owner)[-1] == ("copy/", 1) and ("box2/", 1) in missing(site.owner)
    assert missing(site.carol) == [("1978", 1)] and group(site.carol, "1978") == {site.second}
    shown = site.owner.get("/api/places/missing").json()
    assert next(g["photo"] for g in shown if g["key"] == "box2/") == site.second
    site.owner.post("/api/photos/change", json={"ids": [site.second], "location": DAYTON})
    assert "box2/" not in dict(missing(site.owner)) and missing(site.carol) == []
    assert site.client(None).get("/api/places/missing").status_code == 401


BORN = {"k": "day", "y": 1950, "m": 3, "d": 14}


@pytest.mark.parametrize("born, age, label", [
    (BORN, 2, "1952 to 1953"), ({"k": "day", "y": 1950, "m": 1, "d": 1}, 2, "1952"), (BORN, 0, "1950 to 1951"),
    ({"k": "year", "y": 1950}, 2, "1952 to 1953"), ({"k": "about", "y": 1950}, 2, "About 1952"),
    ({"k": "range", "y": 1950, "to": 1952}, 2, "1952 to 1955"), ({"k": "day", "y": 1952, "m": 2, "d": 29}, 1, "1953 to 1954")])
def test_a_date_from_an_age(born, age, label):
    taken = dates.from_age(born, age)
    assert dates.label(taken) == label and dates.clean(taken) == taken


@pytest.mark.parametrize("born, taken, label", [
    (BORN, {"k": "day", "y": 1952, "m": 3, "d": 13}, "age 1"), (BORN, {"k": "day", "y": 1952, "m": 3, "d": 14}, "age 2"),
    (BORN, {"k": "year", "y": 1952}, "age 1 to 2"), (BORN, {"k": "month", "y": 1950, "m": 9}, "under 1"),
    (BORN, {"k": "year", "y": 1950}, "under 1"), (BORN, {"k": "year", "y": 1949}, "not born yet"),
    (BORN, {"k": "about", "y": 1960}, "about age 10"), (BORN, {"k": "season", "y": 1952, "s": 7}, "age 2"),
    (BORN, {"k": "season", "y": 1952, "s": 1}, "age 1 to 2"), ({"k": "year", "y": 1810}, {"k": "year", "y": 1890}, "age 79 to 80")])
def test_ages(born, taken, label):
    assert dates.age_label(born, taken) == label


def hide_family(site, name="Carol"):
    """Turn off family details for a user, who then sees no birth dates, relationships or notes."""
    assert site.owner.patch(f"/api/users/{site.users[name]}", json={"can_family": False}).status_code == 200


def person(client, name):
    return next((p for p in client.get("/api/library").json()["people"] if p["name"] == name), None)


def set_born(site, name, born):
    return site.owner.put(f"/api/people/{person(site.owner, name)['id']}/born", json={"born": born})


def test_the_owner_dates_a_photo_by_an_age(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    where = f"/api/photos/{site.first}/from-age"
    assert "birth date" in site.owner.get(where, params={"person": "Mary", "age": 2}).json()["detail"]
    assert set_born(site, "Mary", BORN).status_code == 200
    set_born(site, "Bob", {"k": "year", "y": 1940})
    assert set_born(site, "Bob", {"k": "year", "y": 990}).status_code == 400
    assert person(site.owner, "Mary")["born_label"] == "March 14, 1950"
    for age in ("two", "-1", "121", "90"):  # the last would be in the future
        assert site.owner.get(where, params={"person": "Mary", "age": age}).status_code == 400
    found = site.owner.get(where, params={"person": "mary", "age": 2}).json()
    assert found["date_label"] == "1952 to 1953" and found["ages"] == {"Bob": "age 11 to 13"}
    assert (found["date"]["first"], found["date"]["last"]) == ("1952-03-14", "1953-03-13")
    assert found["path"] == "1952/01/19520101_000000_sc.jpg"
    site.owner.post("/api/photos/change", json={"ids": [site.first], "date": found["date"]})
    assert detail(site.owner, site.first)["ages"] == {"Mary": "age 2", "Bob": "age 11 to 13"}
    assert "already has a date" in site.owner.get(where, params={"person": "Mary", "age": 2}).json()["detail"]
    mary = person(site.owner, "Mary")["id"]
    assert site.owner.get("/api/photos", params={"view": "person", "value": mary}).json()["photos"][0]["age"] == "age 2"
    assert "1950" not in json.dumps(tags(site.library / found["path"]))  # it is not written into the photo


def test_a_relative_without_family_details_suggests_an_age_but_never_sees_a_birth_date(site):
    hide_family(site)
    tag(site.app.state, site.first, "Mary")
    assert suggest(site.carol, site.first, "age", {"person": "Bob", "age": 2}).status_code == 400
    assert suggest(site.carol, site.first, "age", {"person": "Mary", "age": 3}).status_code == 200
    assert suggest(site.carol, site.first, "age", {"person": "Mary", "age": 2}).status_code == 200  # replaces the first
    [age] = detail(site.owner, site.first)["suggestions"]
    assert age["label"] == "Mary is 2 here" and "birth date" in age["problem"]
    assert decide(site.owner, age).status_code == 400
    set_born(site, "Mary", BORN)
    suggest(site.ray, site.first, "date", SUMMER)

    mary = person(site.carol, "Mary")
    assert "born" not in mary and "born_label" not in mary
    seen = detail(site.carol, site.first)
    assert "ages" not in seen and not {"date", "date_label", "problem"} & set(seen["suggestions"][0])
    assert "age" not in site.carol.get("/api/photos", params={"view": "person", "value": mary["id"]}).json()["photos"][0]
    assert site.carol.get(f"/api/photos/{site.first}/from-age", params={"person": "Mary", "age": 2}).status_code == 403
    assert site.carol.put(f"/api/people/{mary['id']}/born", json={"born": None}).status_code == 403

    review = detail(site.owner, site.first)["suggestions"]
    assert review[0]["date_label"] == "1952 to 1953"
    assert site.owner.post(f"/api/photos/{site.first}/approve", json={"ids": [s["id"] for s in review]}).status_code == 400
    done = decide(site.owner, review[0]).json()
    after = detail(site.owner, site.first)
    assert after["date_label"] == "1952 to 1953"
    assert [(s["status"], s["label"]) for s in after["suggestions"]] == [("approved", "Mary is 2 here"), ("declined", "Summer 1978")]
    assert detail(site.carol, site.first)["date"] == {"k": "range", "y": 1952, "to": 1953}  # without her birthday
    assert suggest(site.carol, site.first, "age", {"person": "Mary", "age": 4}).status_code == 400  # it has a date now
    site.owner.post("/api/undo", json={"ids": [done["change"]]})
    back = detail(site.owner, site.first)
    assert not back["date"] and [s["status"] for s in back["suggestions"]] == ["pending"] * 2
    assert decide(site.owner, back["suggestions"][0], value={"k": "year", "y": 1952}).status_code == 200


def test_birth_dates_survive_renaming_joining_and_untagging(site):
    tag(site.app.state, site.first, "Mary")
    set_born(site, "Mary", BORN)
    suggest(site.carol, site.first, "age", {"person": "Mary", "age": 2})
    rename = lambda name, to: site.owner.patch(f"/api/people/{person(site.owner, name)['id']}", json={"name": to})
    rename("Mary", "Maria")
    assert person(site.owner, "Maria")["born"] == BORN
    assert detail(site.owner, site.first)["suggestions"][0]["date_label"] == "1952 to 1953"
    tag(site.app.state, site.second, "Aunt Mary")
    rename("Maria", "Aunt Mary")  # who has none yet
    assert person(site.owner, "Aunt Mary")["born"] == BORN and not person(site.owner, "Maria")
    tag(site.app.state, site.first, "Bob")
    set_born(site, "Bob", {"k": "year", "y": 1940})
    rename("Bob", "Aunt Mary")
    assert person(site.owner, "Aunt Mary")["born"] == BORN  # her own is kept
    for photo_id in (site.first, site.second):
        site.owner.post("/api/photos/change", json={"ids": [photo_id], "remove_person": "Aunt Mary"})
    assert not person(site.owner, "Aunt Mary")
    tag(site.app.state, site.first, "Aunt Mary")
    assert person(site.owner, "Aunt Mary")["born"] == BORN
    set_born(site, "Aunt Mary", None)
    assert person(site.owner, "Aunt Mary")["born"] is None


def test_a_library_from_before_birth_dates_opens(site):
    tag(site.app.state, site.first, "Mary")
    with sqlite3.connect(site.data / "photocollab.db") as con:
        con.execute("ALTER TABLE people DROP COLUMN born")
    again = TestClient(create_app(Config(source=site.source, data=site.data, scan_minutes=0)), headers=HEADERS)
    again.post("/api/login", json={"username": "owner", "password": "long enough"})
    assert person(again, "Mary")["born"] is None


def set_family(client, person_id, **family):
    return client.put(f"/api/people/{person_id}/family", json={"family": [{"name": n, "kind": k} for n, k in family.items()]})


def family(site, name):
    return {one["name"]: one["kind"] for one in person(site.owner, name)["family"]}


def test_death_dates(site):
    hide_family(site)
    tag(site.app.state, site.first, "Mary")
    mary = person(site.owner, "Mary")["id"]
    set_died = lambda died, client=site.owner: client.put(f"/api/people/{mary}/died", json={"died": died})
    set_born(site, "Mary", BORN)
    assert "before the birth date" in set_died({"k": "year", "y": 1949}).json()["detail"]
    assert datetime.now().strftime("%m%d") == "1231" \
        or "death date is in the future" in set_died({"k": "day", "y": datetime.now().year, "m": 12, "d": 31}).json()["detail"]
    assert set_died({"k": "year", "y": 1977}).status_code == 200
    assert person(site.owner, "Mary")["died_label"] == "1977"
    assert set_born(site, "Mary", {"k": "year", "y": 1978}).status_code == 400
    assert person(site.owner, "Mary")["born"] == BORN
    for year, label in ((1977, "age 26 to 27"), (1978, "after their death")):
        site.owner.post("/api/photos/change", json={"ids": [site.first], "date": {"k": "year", "y": year}})
        assert detail(site.owner, site.first)["ages"] == {"Mary": label}
    path = next(site.library.rglob("1978/**/*.jpg"))
    assert "1977" not in json.dumps(tags(path))  # it is not written into the photo
    assert set_died(None, site.carol).status_code == 403 and not {"died", "died_label", "family"} & set(person(site.carol, "Mary"))
    site.owner.patch(f"/api/people/{mary}", json={"name": "Maria"})
    assert person(site.owner, "Maria")["died"] == {"k": "year", "y": 1977}


def test_relatives_show_from_both_sides(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    mary, bob = (person(site.owner, name)["id"] for name in ("Mary", "Bob"))
    assert set_family(site.owner, mary, Bob="child", Ann="aunt").status_code == 200  # Ann is in no photo
    assert family(site, "Mary") == {"Bob": "child", "Ann": "aunt"} and family(site, "Bob") == {"Mary": "parent"}
    for bad in ({"Mary": "child"}, {"mary": "child"}, {"Ann": "boss"}, {"Ann": "child", "ANN": "aunt"}, {" ": "child"}):
        assert set_family(site.owner, mary, **bad).status_code == 400
    hide_family(site)
    assert set_family(site.carol, mary).status_code == 403 and set_family(site.owner, 9999).status_code == 404
    assert len(family(site, "Mary")) == 2
    tag(site.app.state, site.second, "Ann")
    assert family(site, "Ann") == {"Mary": "niece"}
    set_family(site.owner, bob, Mary="sibling")  # changed from the other side
    assert family(site, "Mary") == {"Ann": "aunt", "Bob": "sibling"}
    site.owner.post("/api/photos/change", json={"ids": [site.first], "remove_person": "Bob"})
    assert family(site, "Mary")["Bob"] == "sibling"  # kept while in no photo
    set_family(site.owner, mary)
    with site.app.state.db.read() as con:
        assert not con.execute("SELECT 1 FROM people WHERE name = 'Bob'").fetchone()  # nothing is known about him anymore


def test_relatives_follow_a_new_name_and_joining(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    tag(site.app.state, site.second, "Aunt Mary")
    ids = {name: person(site.owner, name)["id"] for name in ("Mary", "Bob", "Aunt Mary")}
    set_family(site.owner, ids["Mary"], Bob="child", Zoe="cousin", **{"Aunt Mary": "sibling"})
    set_family(site.owner, ids["Aunt Mary"], Bob="niece", Mary="sibling")
    site.owner.patch(f"/api/people/{ids['Bob']}", json={"name": "Robert"})
    assert family(site, "Mary") == {"Robert": "child", "Aunt Mary": "sibling", "Zoe": "cousin"}
    site.owner.patch(f"/api/people/{ids['Mary']}", json={"name": "Aunt Mary"})
    assert family(site, "Aunt Mary") == {"Robert": "niece", "Zoe": "cousin"}  # her own is kept, and she is not her own sister
    assert family(site, "Robert") == {"Aunt Mary": "aunt"}


def people_in(path):
    """The entries of PersonInImageWDetails in a file, by name."""
    out = subprocess.run(["exiftool", "-json", "-struct", "-XMP-iptcExt:PersonInImageWDetails", path],
                         capture_output=True, text=True, check=True).stdout
    return {entry["PersonName"]: {key: part for key, part in entry.items() if key != "PersonName"}
            for entry in json.loads(out)[0].get("PersonInImageWDetails", [])}


def set_details(site, name, description="", *links):
    return site.owner.put(f"/api/people/{person(site.owner, name)['id']}/details",
                          json={"description": description, "links": links})


TREE = "https://example.org/tree?a=1,2&b={3}[4]|5"
TRICKY = "{Ran, with 'Bob'} the [bakery] | on \"Main\" St.,\n|then=retired}] José"


def test_details_are_written_for_everyone_in_the_photo(site):
    tag(site.app.state, site.first, "Mary", "Bob", "Zoë | {Lee}, Jr.")
    tag(site.app.state, site.second, "Mary")
    first, second = site.library / "Undated/scan_0147.jpg", site.library / "Undated/scan_0148.jpg"
    assert people_in(first) == {"Mary": {}, "Bob": {}, "Zoë | {Lee}, Jr.": {}}
    changed = detail(site.owner, site.first)["modified_at"]
    originals = {p: p.read_bytes() for p in site.source.rglob("*") if p.is_file()}

    assert set_details(site, "Mary", TRICKY, TREE, "", TREE, "urn:x:7").status_code == 200
    set_details(site, "Bob", "007")
    assert site.owner.get("/api/library").json()["writer"]["left"] == 2
    site.app.state.writer.look()
    status = site.owner.get("/api/library").json()["writer"]
    assert (status["left"], status["done"], status["problems"]) == (0, 2, 0)
    mary = {"PersonDescription": TRICKY, "PersonId": [TREE, "urn:x:7"]}
    assert people_in(first) == {"Mary": mary, "Bob": {"PersonDescription": "007"}, "Zoë | {Lee}, Jr.": {}}
    assert people_in(second) == {"Mary": mary}
    assert tags(first)["XMP-iptcExt:PersonInImage"] == ["Bob", "Mary", "Zoë | {Lee}, Jr."]
    assert detail(site.owner, site.first)["modified_at"] == changed
    assert originals == {p: p.read_bytes() for p in site.source.rglob("*") if p.is_file()}

    removed = site.owner.post("/api/photos/change", json={"ids": [site.first], "remove_person": "Mary"}).json()
    assert "Mary" not in people_in(first)
    site.owner.post("/api/undo", json={"ids": removed["changes"]})
    assert people_in(first)["Mary"] == mary
    set_details(site, "Mary")
    site.app.state.writer.look()
    assert people_in(first)["Mary"] == people_in(second)["Mary"] == {}


def test_details_follow_a_new_name_and_joining(site):
    tag(site.app.state, site.first, "Mary")
    tag(site.app.state, site.second, "Aunt Mary")
    set_details(site, "Mary", "Baker", "urn:x:1")
    set_details(site, "Aunt Mary", "", "urn:x:2")
    site.owner.patch(f"/api/people/{person(site.owner, 'Mary')['id']}", json={"name": "Aunt Mary"})
    site.app.state.writer.look()
    for name in ("scan_0147.jpg", "scan_0148.jpg"):
        assert people_in(site.library / "Undated" / name) == {
            "Aunt Mary": {"PersonDescription": "Baker", "PersonId": ["urn:x:2", "urn:x:1"]}}
    for photo_id in (site.first, site.second):
        site.owner.post("/api/photos/change", json={"ids": [photo_id], "remove_person": "Aunt Mary"})
    tag(site.app.state, site.first, "Aunt Mary")
    assert person(site.owner, "Aunt Mary")["description"] == "Baker"  # kept while in no photo


def test_details_are_checked_and_can_be_kept_from_a_user(site):
    hide_family(site)
    tag(site.app.state, site.first, "Mary")
    assert set_details(site, "Mary", "Baker", "not a link").status_code == 400
    assert set_details(site, "Mary", "x" * 2001).status_code == 400
    assert set_details(site, "Mary", "Baker", TREE).status_code == 200
    assert not {"description", "links"} & set(person(site.carol, "Mary"))
    assert "Baker" not in json.dumps(detail(site.carol, site.first))
    mary = person(site.owner, "Mary")["id"]
    assert site.carol.put(f"/api/people/{mary}/details", json={"description": "", "links": []}).status_code == 403


def test_a_file_that_cannot_be_written_does_not_stop_the_others(site, monkeypatch):
    tag(site.app.state, site.first, "Mary")
    tag(site.app.state, site.second, "Mary")
    set_details(site, "Mary", "Baker")
    real = metadata.write

    def write(path, *args, **more):
        if path.name.startswith(f".{site.first}."):
            raise metadata.MetadataError("no")
        real(path, *args, **more)
    monkeypatch.setattr(metadata, "write", write)
    site.app.state.writer.look()
    status = site.owner.get("/api/library").json()["writer"]
    assert (status["left"], status["done"], status["problems"]) == (0, 2, 1)
    assert people_in(site.library / "Undated/scan_0148.jpg")["Mary"] == {"PersonDescription": "Baker"}
    monkeypatch.undo()
    create_app(Config(source=site.source, data=site.data, scan_minutes=0)).state.writer.look()  # after a restart
    assert people_in(site.library / "Undated/scan_0147.jpg")["Mary"] == {"PersonDescription": "Baker"}


FOUND = ("-XMP-iptcExt:PersonInImageWDetails={PersonName=Mary,PersonName-de=Maria,PersonDescription=Waving,PersonId=[urn:y:12],"
         "PersonCharacteristic=[{CvTermName=tall,CvTermId=urn:y:tall}]}", "-XMP-iptcExt:PersonInImageWDetails={PersonDescription=A stranger}")


@pytest.mark.parametrize("ext", ["jpg", "png", "tif", "webp", "gif", "heic"])
def test_details_already_in_a_file_are_kept(tmp_path, ext):
    source = tmp_path / "photos"
    make_photo(source / f"a.{ext}", 1, FOUND)
    app = create_app(Config(source=source, data=tmp_path / "data", scan_minutes=0))
    app.state.library.scan()
    owner = TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    site, file = SimpleNamespace(owner=owner, app=app), tmp_path / f"data/library/Undated/a.{ext}"
    photo_id = owner.get("/api/photos").json()["photos"][0]["id"]
    assert detail(owner, photo_id)["people"] == ["Mary"]

    def entries():
        out = subprocess.run(["exiftool", "-json", "-struct", "-PersonInImageWDetails", file], capture_output=True, text=True)
        return json.loads(out.stdout)[0].get("PersonInImageWDetails", [])
    start = entries()
    tag(site.app.state, photo_id, "Bob")
    set_details(site, "Mary", "Baker", "urn:x:1")
    app.state.writer.look()
    mary = next(e for e in entries() if e.get("PersonName") == "Mary")
    assert mary["PersonDescription"] == "Baker\nWaving" and mary["PersonId"] == ["urn:x:1", "urn:y:12"]
    assert mary["PersonName-de"] == "Maria" and mary["PersonCharacteristic"][0]["CvTermId"] == "urn:y:tall"
    assert {"PersonDescription": "A stranger"} in entries() and len(entries()) == 3
    set_details(site, "Mary")
    app.state.writer.look()
    gone = owner.post("/api/photos/change", json={"ids": [photo_id], "remove_person": "Bob"}).json()["changes"]
    assert sorted(entries(), key=str) == sorted(start, key=str)  # as if we were never there
    owner.post("/api/undo", json={"ids": gone})
    owner.patch(f"/api/people/{person(owner, 'Mary')['id']}", json={"name": "Mary Ann"})
    assert next(e for e in entries() if e.get("PersonName") == "Mary Ann")["PersonDescription"] == "Waving"
    gone = owner.post("/api/photos/change", json={"ids": [photo_id], "remove_person": "Mary Ann"}).json()["changes"]
    assert [e.get("PersonName") for e in entries() if e.get("PersonName") != "Bob"] == [None]
    owner.post("/api/undo", json={"ids": gone})
    assert "Waving" in json.dumps(entries())


def test_a_library_from_before_details_reads_its_files_first(tmp_path):
    source = tmp_path / "photos"
    make_photo(source / "a.jpg", 1, FOUND)
    config = Config(source=source, data=tmp_path / "data", scan_minutes=0)
    create_app(config).state.library.scan()
    with sqlite3.connect(tmp_path / "data/photocollab.db") as con:
        con.executescript("""DELETE FROM photo_people; DELETE FROM people; DROP INDEX photos_unwritten;
            ALTER TABLE photos DROP COLUMN people_found; ALTER TABLE photos DROP COLUMN unwritten;
            ALTER TABLE people DROP COLUMN description; ALTER TABLE people DROP COLUMN links;""")
    app = create_app(config)
    owner = TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    photo_id = owner.get("/api/photos").json()["photos"][0]["id"]
    tag(app.state, photo_id, "Bob")  # before any scan
    found = subprocess.run(["exiftool", "-json", "-struct", "-PersonInImageWDetails", tmp_path / "data/library/Undated/a.jpg"],
                           capture_output=True, text=True).stdout
    assert all(text in found for text in ("Bob", "Mary", "Waving", "A stranger"))
    app.state.library.scan()
    with app.state.db.read() as con:
        assert "Bob" not in con.execute("SELECT people_found FROM photos").fetchone()[0]


def test_profiles(site):
    me = site.carol.get("/api/me").json()["user"]
    assert me["username"] == "Carol" and me["first_name"] == me["email"] == "" and me["picture"] is None and me["can_suggest"]
    comment(site.carol, site.first, "Hello")
    assert detail(site.ray, site.first)["comments"][0]["by"] == "Carol"
    new = {"first_name": " Carol  Ann ", "middle_name": "Marie", "last_name": "Lee", "email": "carol@example.com"}
    assert site.carol.patch("/api/me", json={**new, "role": "owner", "can_comment": False}).status_code == 200
    me = site.carol.get("/api/me").json()["user"]
    assert me["first_name"] == "Carol Ann" and me["email"] == "carol@example.com"
    assert me["role"] == "relative" and me["can_comment"]  # these are the owner's to change
    seen = detail(site.ray, site.first)
    assert seen["comments"][0]["by"] == "Carol Ann Lee"
    assert "example.com" not in json.dumps(seen) and "Marie" not in json.dumps(seen)
    assert next(u for u in site.owner.get("/api/users").json() if u["username"] == "Carol")["email"] == "carol@example.com"
    for bad in ({"email": "carol"}, {"email": "a@b.c\nx@y.z"}, {"first_name": "x" * 101}):
        assert site.carol.patch("/api/me", json=bad).status_code == 400
    site.carol.patch("/api/me", json={"email": "", "first_name": "", "last_name": ""})
    assert me["layout"] == "right" and site.carol.patch("/api/me", json={"layout": "below"}).status_code == 200
    assert site.carol.get("/api/me").json()["user"]["layout"] == "below"
    assert site.ray.get("/api/me").json()["user"]["layout"] == "right"  # everyone chooses their own
    assert site.carol.patch("/api/me", json={"layout": "sideways"}).status_code == 422
    assert site.carol.get("/api/me").json()["user"]["email"] == ""
    assert detail(site.ray, site.first)["comments"][0]["by"] == "Carol"


def test_profile_pictures(site, monkeypatch):
    out = io.BytesIO()
    exif = Image.Exif()
    exif[0x010E], exif[0x0112] = "a secret note", 6  # its description, and that it is on its side
    picture = Image.new("RGB", (900, 600), "red")
    picture.paste("blue", (450, 0, 900, 600))
    picture.save(out, "JPEG", exif=exif)
    address = f"/api/users/{site.users['Carol']}/picture"
    assert site.carol.get(address).status_code == 404
    assert site.carol.put("/api/me/picture", content=out.getvalue()).status_code == 200
    kept = site.carol.get(address)
    assert kept.headers["content-type"] == "image/webp" and b"secret" not in kept.content
    with Image.open(io.BytesIO(kept.content)) as image:
        assert image.size == (256, 256) and not image.getexif()
        top, bottom = image.convert("RGB").getpixel((128, 20)), image.convert("RGB").getpixel((128, 236))
        assert top[0] > 200 > 60 > top[2] and bottom[2] > 200 > 60 > bottom[0]  # turned upright
    assert site.owner.get(address).content == kept.content
    assert site.ray.get(address).status_code == 404 and site.client(None).get(address).status_code == 401
    first = site.carol.get("/api/me").json()["user"]["picture"]
    for bad in (b"", b"<svg onload=alert(1)>", b"%PDF-1.4", out.getvalue()[:300]):
        assert site.carol.put("/api/me/picture", content=bad).status_code == 400
    monkeypatch.setattr("photocollab.profiles.PICTURE_PIXELS", 1000)
    assert "too many pixels" in site.carol.put("/api/me/picture", content=out.getvalue()).json()["detail"]
    monkeypatch.setattr("photocollab.profiles.PICTURE_BYTES", 1000)
    assert "too large" in site.carol.put("/api/me/picture", content=out.getvalue()).json()["detail"]
    assert site.carol.get("/api/me").json()["user"]["picture"] == first
    assert site.carol.delete("/api/me/picture").status_code == 200
    assert site.carol.get(address).status_code == 404 and site.carol.get("/api/me").json()["user"]["picture"] is None


def test_permissions(site):
    carol = f"/api/users/{site.users['Carol']}"
    assert site.owner.patch(carol, json={"can_suggest": False, "first_name": "Carol", "email": "c@example.com"}).status_code == 200
    me = site.carol.get("/api/me").json()["user"]  # still signed in
    assert not me["can_suggest"] and me["can_comment"] and me["first_name"] == "Carol" and me["email"] == "c@example.com"
    for kind, value in (("date", SUMMER), ("person", "Frank"), ("location", {"name": "The lake", "lat": None, "lon": None})):
        face = add_face(site.app.state, site.first) if kind == "person" else None
        assert suggest(site.carol, site.first, kind, value, face).status_code == 403
        assert suggest(site.ray, site.first, kind, value, face).status_code == 200
    assert comment(site.carol, site.first, "Hi").status_code == 200
    site.owner.patch(carol, json={"can_suggest": True, "can_comment": False})
    assert suggest(site.carol, site.first, "date", SUMMER).status_code == 200
    assert comment(site.carol, site.first, "Hi").status_code == 403

    other = site.owner.post("/api/albums", json={"name": "Other"}).json()["id"]
    site.owner.patch(f"/api/albums/{other}", json={"add": [i for i in site.ids.values() if i not in (site.first, site.second)][:1]})
    site.owner.patch(carol, json={"albums": [other, 999]})
    assert [a["id"] for a in site.carol.get("/api/library").json()["albums"]] == [other]
    assert [a["id"] for a in site.ray.get("/api/library").json()["albums"]] == [site.album]
    assert site.carol.get(f"/api/photos/{site.first}").status_code == 404
    site.owner.patch(carol, json={"albums": []})
    assert site.carol.get("/api/library").json()["all"] == 0
    assert site.carol.patch(f"/api/users/{site.users['Ray']}", json={"can_comment": False}).status_code == 403


def test_deleting_a_user(site):
    carol, owner = site.users["Carol"], site.owner
    owner.patch(f"/api/users/{carol}", json={"email": "c@example.com", "middle_name": "Q"})
    suggest(site.carol, site.first, "date", SUMMER)
    site.carol.post(f"/api/photos/{site.first}/comments", json={"text": "At the lake"})
    album = site.carol.post("/api/albums", json={"name": "Mine"}).json()["id"]
    assert site.carol.patch(f"/api/albums/{album}", json={"name": "Ours"}).status_code == 200
    chat = site.carol.post("/api/chats", json={"users": [site.users["Ray"]], "text": "See you there"}).json()["id"]
    owner.post(f"/api/users/{carol}/reset")
    assert site.ray.delete(f"/api/users/{carol}").status_code == 403
    assert owner.delete("/api/users/1").status_code == 404  # the owner
    assert owner.delete(f"/api/users/{carol}").status_code == 200

    assert site.carol.get("/api/library").status_code == 401
    assert site.client(None).post("/api/login", json={"username": "Carol", "password": "long enough"}).status_code == 401
    assert [user["name"] for user in owner.get("/api/users").json()] == ["Ray"]
    for method, path, body in (("patch", "", {"active": True, "password": "long enough"}), ("post", "/reset", None), ("delete", "", None)):
        assert owner.request(method, f"/api/users/{carol}{path}", json=body).status_code == 404
    photo = detail(owner, site.first)
    assert [c["by"] for c in photo["comments"]] == ["Carol"] and [s["by"] for s in photo["suggestions"]] == ["Carol"]
    assert decide(owner, photo["suggestions"][0]).status_code == 200
    albums = {a["id"]: a for a in owner.get("/api/library").json()["albums"]}
    assert albums[album]["by"] == "Carol" and albums[album]["name"] == "Mine"
    approve_albums(site)  # what they changed before is still decided on
    albums = {a["id"]: a for a in owner.get("/api/library").json()["albums"]}
    assert albums[album]["name"] == "Ours" and albums[album]["by"] == "Carol" and albums[site.album]["users"] == [site.users["Ray"]]
    with site.app.state.db.read() as con:
        kept = " ".join(f"{row['before']} {row['after']}" for row in con.execute("SELECT * FROM history WHERE item = 'users'"))
        assert "c@example.com" not in kept and '"Q"' not in kept and "arol" in kept
        assert not con.execute("SELECT 1 FROM reset_links").fetchone()
    talk = site.ray.get(f"/api/chats/{chat}").json()
    assert [(m["by"], m["text"]) for m in talk["messages"]] == [("Carol", "See you there")] and not talk["people"][0]["active"]
    assert "Carol" not in {one["name"] for one in site.ray.get("/api/chats/people").json()}
    # Someone else can have the username, and is another person.
    again = owner.post("/api/users", json={"username": "carol", "password": "long enough"}).json()["id"]
    assert again != carol and site.client("carol").get("/api/library").json()["albums"] == []


@pytest.mark.parametrize("comments, messages", [(True, False), (False, True), (True, True)])
def test_deleting_what_a_deleted_user_wrote(site, comments, messages):
    carol, owner, path = site.users["Carol"], site.owner, f"/api/photos/{site.first}/comments"
    said = lambda client, text, **more: client.post(path, json={"text": text, **more})
    said(site.carol, "Zebra at the lake")
    first = detail(owner, site.first)["comments"][0]["id"]
    said(owner, "Which lake?", reply_to=first)
    said(site.carol, "Quagga lake", reply_to=detail(owner, site.first)["comments"][1]["id"])
    said(site.carol, "Okapi, taken back")
    taken = detail(owner, site.first)["comments"][-1]["id"]
    assert site.carol.delete(f"/api/comments/{taken}").status_code == 200
    chat = site.carol.post("/api/chats", json={"users": [site.users["Ray"]], "text": "See you there"}).json()["id"]
    asked = site.ray.get(f"/api/chats/{chat}").json()["messages"][0]["id"]
    site.ray.post(f"/api/chats/{chat}/messages", json={"text": "Yes", "reply_to": asked})
    assert site.ray.delete(f"/api/users/{carol}?comments=true").status_code == 403
    assert owner.delete(f"/api/users/{carol}", params={"comments": comments, "messages": messages}).status_code == 200

    left = [c["text"] for c in detail(owner, site.first)["comments"]]
    assert left == (["Which lake?"] if comments else ["Zebra at the lake", "Which lake?", "Quagga lake"])
    talk = site.ray.get(f"/api/chats/{chat}").json()
    assert [m["text"] for m in talk["messages"]] == (["Yes"] if messages else ["See you there", "Yes"])
    assert site.ray.get("/api/chats").status_code == 200 and site.ray.get("/api/alerts").json()["messages"] == (0 if messages else 1)
    with site.app.state.db.read() as con:
        kept = " ".join(f"{row['before']} {row['after']}" for row in con.execute("SELECT * FROM history WHERE item = 'comments'"))
        assert "Which lake?" in kept
        assert [word in kept for word in ("Zebra", "Quagga", "Okapi")] == [not comments] * 3


def token_in(text):
    return text.split("#reset=")[1].split()[0]


def test_the_owner_asks_for_a_new_password_at_the_next_sign_in(site):
    carol, owner = site.users["Carol"], site.owner
    asked = lambda: {user["id"]: user["renew_password"] for user in owner.get("/api/users").json()}[carol]
    ask = lambda on=True: owner.patch(f"/api/users/{carol}", json={"renew_password": on}).status_code

    def enter(password, new=None):
        client = site.client(None)
        answer = client.post("/api/login", json={"username": "Carol", "password": password, **({"new": new} if new else {})})
        return answer.status_code, answer.json(), client.get("/api/library").status_code

    assert not asked() and enter("long enough") == (200, None, 200)
    assert site.ray.patch(f"/api/users/{carol}", json={"renew_password": True}).status_code == 403
    assert ask() == 200 and asked()
    assert site.carol.get("/api/library").status_code == 200  # until they sign out
    assert enter("long enough") == (200, {"choose_password": True}, 401)
    assert enter("wrong password", "my own password")[::2] == (401, 401)
    assert enter("long enough", "short")[::2] == (400, 401) and enter("long enough", "long enough")[::2] == (400, 401)
    assert asked() and enter("long enough", "my own password") == (200, None, 200)
    assert not asked() and enter("long enough")[0] == 401 and enter("my own password") == (200, None, 200)
    assert site.carol.get("/api/library").status_code == 401  # like after any new password

    assert ask() == 200 and ask(False) == 200 and enter("my own password") == (200, None, 200)
    # Any password that they choose themselves will do, but not one from the owner.
    assert ask() == 200 and owner.patch(f"/api/users/{carol}", json={"password": "from the owner"}).status_code == 200 and asked()
    link = owner.post(f"/api/users/{carol}/reset").json()["link"]
    assert site.client(None).post("/api/reset", json={"token": link.split("=")[1], "password": "from the link"}).status_code == 200 and not asked()
    client = site.client(None)
    client.post("/api/login", json={"username": "Carol", "password": "from the link"})
    assert ask() == 200 and client.post("/api/password", json={"current": "from the link", "new": "in the settings"}).status_code == 200 and not asked()

    new = owner.post("/api/users", json={"username": "Dan", "password": "first one", "renew_password": True}).json()["id"]
    assert {user["id"]: user["renew_password"] for user in owner.get("/api/users").json()}[new]
    assert site.client(None).post("/api/login", json={"username": "Dan", "password": "first one"}).json() == {"choose_password": True}


def test_forgotten_password_goes_through_the_owner(site):
    carol, visitor = site.users["Carol"], site.client(None)
    asked = lambda: {user["username"] for user in site.owner.get("/api/users").json() if user["asked"]}
    known, unknown = (visitor.post("/api/forgot", json={"name": name}) for name in ("Carol", "Caro"))
    assert (known.status_code, known.content) == (unknown.status_code, unknown.content) == (200, b"null")
    assert asked() == {"Carol"} and site.owner.get("/api/alerts").json()["resets"] == 1 and site.owner.get("/api/library").json()["resets"] == 1
    assert "resets" not in site.ray.get("/api/library").json()
    assert site.ray.post(f"/api/users/{carol}/reset").status_code == 403
    old, new = (token_in(site.owner.post(f"/api/users/{carol}/reset").json()["link"]) for _ in range(2))
    assert asked() == set()

    assert visitor.post("/api/reset/look", json={"token": new}).json() == {"username": "Carol"}
    assert visitor.post("/api/reset", json={"token": new, "password": "short"}).status_code == 400
    assert visitor.post("/api/reset", json={"token": new, "password": "brand new one"}).status_code == 200
    assert visitor.get("/api/me").json()["user"]["username"] == "Carol"
    assert site.carol.get("/api/library").status_code == 401  # signed out elsewhere
    site.client("Carol", "brand new one")
    for token in (old, new, "", "x"):  # each works once, and older ones not after a new password
        assert visitor.post("/api/reset", json={"token": token, "password": "yet another"}).status_code == 404
    with site.app.state.db.write() as con:
        assert new not in str([tuple(row) for row in con.execute("SELECT * FROM history")])


def test_reset_links_end(site):
    carol = site.users["Carol"]
    make = lambda: token_in(site.owner.post(f"/api/users/{carol}/reset").json()["link"])
    look = lambda token: site.client(None).post("/api/reset/look", json={"token": token}).status_code
    token = make()
    assert look(token) == 200
    with site.app.state.db.write() as con:
        con.execute("UPDATE reset_links SET expires_at = ?", (time.time() - 1,))
    assert look(token) == 404
    for change in ({"password": "from the owner"}, {"active": False}):
        token = make()
        site.owner.patch(f"/api/users/{carol}", json=change)
        assert look(token) == 404
    assert site.owner.post(f"/api/users/{carol}/reset").status_code == 400  # has no access
    site.client(None).post("/api/forgot", json={"name": "carol"})
    assert site.owner.get("/api/library").json()["resets"] == 0


def test_forgotten_password_by_email(site, monkeypatch):
    mail, sent = site.app.state.mail, []
    mail.host, mail.sender, mail.address = "smtp.example.com", "photos@example.com", "https://photos.example.com/"
    monkeypatch.setattr(mail, "send", lambda *message: sent.append(message))
    site.owner.patch(f"/api/users/{site.users['Carol']}", json={"email": "Carol@example.com"})
    visitor = site.client(None)
    for name in ("arol@example.com", "carol@example.co", "%", ""):
        visitor.post("/api/forgot", json={"name": name})
    assert not sent
    # Where the link goes to does not come from the request.
    assert visitor.post("/api/forgot", json={"name": " carol@example.com "}, headers={"Host": "evil.example"}).status_code == 200
    ((to, _, text),) = sent
    assert to == "Carol@example.com" and "https://photos.example.com/#reset=" in text and "evil" not in text
    assert site.owner.get("/api/library").json()["resets"] == 0
    assert visitor.post("/api/reset", json={"token": token_in(text), "password": "brand new one"}).status_code == 200

    def broken(*_):
        raise OSError("no connection")

    monkeypatch.setattr(mail, "send", broken)
    visitor.post("/api/forgot", json={"name": "Carol"})
    assert site.owner.get("/api/library").json()["resets"] == 1  # so the owner is told instead
    assert "no connection" not in visitor.post("/api/forgot", json={"name": "Carol"}).text
    assert [visitor.post("/api/forgot", json={"name": name}).status_code for name in ("Carol", "carol", "nobody")] == [200, 429, 200]


def test_the_owner_can_reset_through_the_log(site, caplog):
    site.client(None).post("/api/forgot", json={"name": "owner"})
    assert site.client(None).post("/api/reset", json={"token": token_in(caplog.text), "password": "brand new one"}).status_code == 200
    site.client("Owner", "brand new one")


def test_all_photos_can_be_shared(site):
    carol, hidden = f"/api/users/{site.users['Carol']}", site.ids["again.jpg"]
    site.owner.patch(f"/api/albums/{site.album}", json={"users": []})
    assert site.carol.get("/api/library").json()["all"] == 0 and not site.carol.get("/api/me").json()["user"]["all_photos"]
    assert site.carol.patch(carol, json={"all_photos": True}).status_code == 403
    site.owner.patch(carol, json={"all_photos": True})
    make_photo(site.source / "1990/later.jpg", 77)
    site.app.state.library.scan()  # also what is added later
    everything = site.owner.get("/api/photos").json()["total"]
    library = site.carol.get("/api/library").json()
    assert site.carol.get("/api/photos").json()["total"] == library["all"] == everything == len(site.ids) + 1
    assert library["albums"] == [] and "deleted" not in library  # an album is only listed when it is shared
    assert site.carol.get("/api/photos", params={"view": "album", "value": site.album}).json()["total"] == 0
    assert site.carol.get(f"/api/photos/{hidden}/image").status_code == 200
    assert "original" not in detail(site.carol, hidden) and suggest(site.carol, hidden, "date", SUMMER).status_code == 200
    assert detail(site.owner, hidden)["date"] is None or detail(site.owner, hidden)["date_label"] != "Summer 1978"  # it waits for the owner
    assert site.ray.get(f"/api/photos/{hidden}").status_code == 404
    site.owner.post("/api/photos/delete", json={"ids": [hidden]})
    assert site.carol.get(f"/api/photos/{hidden}").status_code == 404
    site.owner.patch(carol, json={"all_photos": False})
    assert site.carol.get("/api/library").json()["all"] == 0


def test_users_make_albums_of_photos_they_see(site):
    hidden, albums = site.ids["again.jpg"], lambda who: {a["name"]: a for a in who.get("/api/library").json()["albums"]}
    inside = lambda who, album: {p["id"] for p in who.get("/api/photos", params={"view": "album", "value": album}).json()["photos"]}
    mine = site.carol.post("/api/albums", json={"name": "Best", "add": [site.first, hidden]}).json()["id"]
    address = f"/api/albums/{mine}"
    assert site.carol.patch(address, json={"add": [hidden, site.second], "remove": [site.first]}).status_code == 200
    assert inside(site.carol, mine) == {site.second} and inside(site.owner, mine) == {site.first}  # the hidden one never got in
    approve_albums(site)
    assert inside(site.carol, mine) == inside(site.owner, mine) == {site.second}
    assert site.carol.get(f"/api/photos/{hidden}").status_code == 404
    assert albums(site.carol)["Best"]["mine"] and "users" not in albums(site.carol)["Best"] and not albums(site.carol)["Lake"]["mine"]
    assert albums(site.owner)["Best"]["by"] == "Carol" and not albums(site.owner)["Best"]["mine"]

    # Others do not see it, but can use the same name, and cannot change it.
    assert "Best" not in albums(site.ray) and inside(site.ray, mine) == set()
    assert site.ray.post("/api/albums", json={"name": "best"}).status_code == 200
    assert site.carol.post("/api/albums", json={"name": "BEST"}).status_code == 400
    for album in (mine, site.album, 999):
        assert site.ray.patch(f"/api/albums/{album}", json={"name": "x"}).status_code == 403
        assert site.ray.delete(f"/api/albums/{album}").status_code == 403
    assert site.carol.patch(address, json={"users": [site.users["Ray"]]}).status_code == 403

    # Sharing it shows the album, but not photos that are not shared with the other user.
    site.owner.patch(address, json={"add": [hidden], "users": list(site.users.values())})
    assert albums(site.ray)["Best"]["count"] == albums(site.carol)["Best"]["count"] == 1
    assert inside(site.ray, mine) == inside(site.carol, mine) == {site.second} and inside(site.owner, mine) == {site.second, hidden}
    assert site.ray.get(f"/api/photos/{hidden}/image").status_code == site.carol.get(f"/api/photos/{hidden}/image").status_code == 404

    # What its maker changes later waits for the owner, but not for the maker.
    site.carol.patch(address, json={"name": "Finest"})
    assert "Finest" in albums(site.carol) and "Best" in albums(site.owner)
    assert "Best" in albums(site.ray) and inside(site.ray, mine) == {site.second}
    assert site.carol.delete(address + "/changes").status_code == 200 and "Best" in albums(site.carol)

    site.owner.patch(f"/api/users/{site.users['Carol']}", json={"albums": [mine]})  # nor does one's own album
    assert site.carol.get("/api/library").json()["all"] == 0 and albums(site.carol)["Best"]["count"] == 0

    site.owner.patch(f"/api/users/{site.users['Carol']}", json={"can_make_albums": False})
    assert site.carol.post("/api/albums", json={"name": "More"}).status_code == site.carol.delete(address).status_code == 403
    site.owner.patch(f"/api/users/{site.users['Carol']}", json={"can_make_albums": True})
    assert site.carol.delete(address).status_code == 200 and "Best" not in albums(site.carol)
    approve_albums(site)
    assert "Best" not in albums(site.owner)


def test_sharing_all_photos_and_users_albums_are_in_the_record(site):
    carol = site.users["Carol"]
    site.owner.patch(f"/api/users/{carol}", json={"all_photos": True})
    album = site.carol.post("/api/albums", json={"name": "Best", "add": [site.first]}).json()["id"]
    with site.app.state.db.read() as con:
        kept = [tuple(row) for row in con.execute(
            "SELECT kind, user_id, item, row_id, json_extract(before, '$.all_photos'), json_extract(after, '$.all_photos'),"
            " json_extract(after, '$.user_id'), history.photo_id FROM history JOIN actions ON actions.id = action_id ORDER BY history.id DESC LIMIT 3")]
    owner = kept[2][1]
    assert owner != carol and kept[::-1] == [("change_user", owner, "users", carol, 0, 1, None, None),
                                             ("add_album", carol, "albums", album, None, None, carol, None),
                                             ("add_album", carol, "album_photos", None, None, None, None, site.first)]


def test_albums_from_before_users_made_them_keep_their_photos(site):
    before = site.owner.get("/api/library").json()["albums"]
    with sqlite3.connect(site.app.state.db.path) as con:
        con.executescript("""
            DROP INDEX albums_name;
            CREATE TABLE old (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, created_at REAL NOT NULL);
            INSERT INTO old SELECT id, name, created_at FROM albums; DROP TABLE albums; ALTER TABLE old RENAME TO albums;""")
    con.close()
    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    client = TestClient(app, headers=HEADERS)
    assert client.post("/api/login", json={"username": "owner", "password": "long enough"}).status_code == 200
    assert client.get("/api/library").json()["albums"] == before and before[0]["count"] == 2 and len(before[0]["users"]) == 2
    client.delete(f"/api/albums/{site.album}")
    with app.state.db.read() as con:  # the other tables still belong to it
        assert not con.execute("SELECT 1 FROM album_photos UNION SELECT 1 FROM album_users").fetchone()
        assert not con.execute("PRAGMA foreign_key_check").fetchall()


def test_accounts_from_before_profiles_keep_working(site):
    with sqlite3.connect(site.app.state.db.path) as con:
        for column in ("first_name", "middle_name", "last_name", "email", "picture", "can_suggest", "can_comment", "layout",
                       "can_make_albums", "all_photos"):
            con.execute(f"ALTER TABLE users DROP COLUMN {column}")
        con.execute("DROP TABLE user_pictures")
    con.close()
    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    carol = TestClient(app, headers=HEADERS)
    assert carol.post("/api/login", json={"username": "carol", "password": "long enough"}).status_code == 200
    me = carol.get("/api/me").json()["user"]
    assert me["can_suggest"] and me["can_comment"] and me["last_name"] == "" and me["layout"] == "right"
    assert suggest(carol, site.first, "date", SUMMER).status_code == 200


def test_the_time_left_counts_photos_that_are_still_being_copied(site):
    state = site.app.state
    for one in (state.library, state.pictures, state.enlarged):
        one.pace.took.clear()
        one.pace.took.extend([2] * 5)
    now = lambda: site.owner.get("/api/library").json()
    assert now()["scan"]["seconds"] is None and now()["pictures"]["seconds"] == 2 * len(site.ids)
    state.library.status.update(running=True, done=1, total=4)
    assert now()["scan"]["seconds"] == 6 and now()["pictures"]["seconds"] == 2 * (len(site.ids) + 3)


def test_larger_thumbnails_are_made_ahead(site):
    pictures, cache = site.app.state.pictures, site.data / "cache"
    enlarged = site.app.state.enlarged
    made = lambda: {int(path.name.split("-")[0]) for path in cache.glob("*/*-medium.webp")}
    asked = site.owner.get(f"/api/photos/{site.first}/image?size=medium")
    assert made() == {site.first} and "max-age" in asked.headers["cache-control"]
    broken = site.ids["19660601_000000_sc.png"]
    (site.library / "1966/06/19660601_000000_sc.png").write_bytes(b"not a photo")
    assert site.owner.get("/api/library").json()["pictures"]["left"] == len(site.ids)
    pictures.look()
    assert made() == set(site.ids.values()) - {broken}
    assert site.owner.get("/api/library").json()["pictures"]["left"] == 0
    assert site.owner.get("/api/library").json()["pictures"]["seconds"] == 0
    assert site.owner.get("/api/library").json()["enlarged"]["left"] == len(site.ids)
    enlarged.look()
    assert len(list(cache.glob("*/*-large.webp"))) == len(site.ids) - 1
    assert site.owner.get("/api/library").json()["enlarged"]["left"] == 0

    make_photo(site.source / "new.jpg", 9)
    site.app.state.library.scan()
    with site.app.state.db.read() as con:
        new = con.execute("SELECT id, path FROM photos ORDER BY id DESC").fetchone()
    pictures.look()
    assert new["id"] in made()
    with site.app.state.library.change() as con:  # deleted for good while its thumbnail was being made
        site.app.state.library.erase(con, new["id"])
    pictures.library.picture = lambda photo_id, *_: (path := site.app.state.library._cache_path(photo_id, "medium")).write_bytes(b"x") and path
    pictures._make(new)
    assert new["id"] not in made()


def test_every_answer_is_protected(site):
    for path in ("/", "/api/photos", f"/api/photos/{site.first}/image", "/api/photos/999999"):
        headers = site.owner.get(path).headers
        assert headers["x-frame-options"] == "DENY" and "img-src 'self' blob: data: https://tile" in headers["content-security-policy"], path
    assert site.owner.get("/api/photos").headers["cache-control"] == "no-store"
    assert site.owner.get("/").headers["cache-control"] == "no-cache"


def test_comments_are_a_conversation_that_never_goes_into_the_file(site):
    path = site.library / "Undated/scan_0147.jpg"
    before = path.read_bytes()
    first = comment(site.carol, site.first, " Is that the dock? ").json()["id"]
    answer = comment(site.owner, site.first, "Yes", first).json()["id"]
    comment(site.ray, site.first, "In 1978")
    seen = detail(site.ray, site.first)["comments"]
    assert [(c["by"], c["text"], c["reply_to"], c["mine"], c["new"]) for c in seen] == [
        ("Carol", "Is that the dock?", None, False, True), ("Owner", "Yes", first, False, True), ("Ray", "In 1978", None, True, False)]
    assert path.read_bytes() == before and not detail(site.owner, site.first)["description"]
    assert site.owner.get("/api/library").json()["review"] == 0  # nothing to approve

    # What is new is counted for each user until they have seen it.
    def new(client):
        tile = next(p for p in client.get("/api/photos?view=comments").json()["photos"] if p["id"] == site.first)
        return client.get("/api/alerts").json()["comments"], tile["new"]
    assert new(site.owner) == (2, 2) and new(site.carol) == (2, 2)
    assert site.owner.post(f"/api/photos/{site.first}/comments/seen", json={"last": answer}).status_code == 200
    assert new(site.owner) == (1, 1) and new(site.carol) == (2, 2)
    site.owner.post(f"/api/photos/{site.first}/comments/seen", json={"last": seen[-1]["id"]})
    site.owner.post(f"/api/photos/{site.first}/comments/seen", json={"last": first})  # an older page changes nothing
    assert new(site.owner) == (0, 0)
    late = site.owner.post("/api/users", json={"username": "Late", "password": "long enough"}).json()["id"]
    site.owner.patch(f"/api/users/{late}", json={"albums": [site.album]})
    assert site.client("late").get("/api/library").json()["new"] == 0  # said before they came

    comment(site.carol, site.second, "Later")
    assert [p["id"] for p in site.ray.get("/api/photos?view=comments").json()["photos"]] == [site.second, site.first]
    assert [p["id"] for p in site.ray.get("/api/photos?q=in 1978").json()["photos"]] == [site.first]

    assert comment(site.carol, site.first, "  ").status_code == 400
    assert comment(site.carol, site.second, "x", first).status_code == 400  # said about another photo
    assert site.ray.delete(f"/api/comments/{first}").status_code == 404  # not theirs
    assert site.carol.delete(f"/api/comments/{first}").status_code == 200
    assert [(c["text"], c["reply_to"]) for c in detail(site.owner, site.first)["comments"]] == [("Yes", None), ("In 1978", None)]
    hidden = site.ids["scan_0147.jpg"] and next(i for i in site.ids.values() if i not in (site.first, site.second))
    assert comment(site.carol, hidden, "x").status_code == 404
    assert site.carol.get(f"/api/photos/{hidden}/comments").status_code == 404
    assert site.carol.post(f"/api/photos/{hidden}/comments/seen", json={"last": 1}).status_code == 404
    assert site.owner.get("/api/users/1/comments").status_code == 404


def test_people_edit_their_own_comments_and_the_owner_removes_any(site):
    said, reply = comment(site.carol, site.first, "At the lkae").json()["id"], comment(site.owner, site.first, "Yes").json()["id"]
    site.owner.post(f"/api/photos/{site.first}/comments/seen", json={"last": reply})
    edit = lambda client, number, text: client.patch(f"/api/comments/{number}", json={"text": text}).status_code
    assert edit(site.carol, said, " At the lake ") == 200
    first, second = detail(site.owner, site.first)["comments"]
    assert first["text"] == "At the lake" and first["edited"] and not first["new"] and not second["edited"]
    assert edit(site.owner, said, "x") == edit(site.carol, reply, "x") == 404  # not theirs, also not for the owner
    assert edit(site.carol, said, "  ") == 400
    assert edit(site.owner, reply, "Yes") == 200 and not detail(site.owner, site.first)["comments"][1]["edited"]  # the same

    carol = next(user["id"] for user in site.owner.get("/api/users").json() if user["username"].lower() == "carol")
    site.owner.patch(f"/api/users/{carol}", json={"can_comment": False})
    assert edit(site.carol, said, "x") == 403
    site.owner.patch(f"/api/users/{carol}", json={"can_comment": True, "albums": []})
    assert edit(site.carol, said, "x") == 404  # they no longer see the photo

    assert site.carol.delete(f"/api/comments/{reply}").status_code == 404
    assert site.owner.delete(f"/api/comments/{said}").status_code == 200
    assert [c["text"] for c in detail(site.owner, site.first)["comments"]] == ["Yes"]


def test_undo_leaves_comments_alone(site):
    change = site.owner.post("/api/photos/change", json={"ids": [site.first], "description": "Dock"}).json()["changes"][0]
    comment(site.carol, site.first, "Nice")
    assert site.owner.post("/api/undo", json={"ids": [change]}).status_code == 200
    assert [c["text"] for c in detail(site.owner, site.first)["comments"]] == ["Nice"]


def test_a_suggested_description_replaces_the_old_one(site):
    site.owner.post("/api/photos/change", json={"ids": [site.first], "description": "A lake"})
    suggest(site.carol, site.first, "description", "The lake")
    suggest(site.carol, site.first, "description", "The lake near Dayton")
    assert suggest(site.ray, site.first, "description", "A lake").status_code == 400  # it says that already
    suggest(site.ray, site.first, "description", "Our lake")
    assert suggest(site.ray, site.first, "description", " ").status_code == 400
    waiting = detail(site.owner, site.first)["suggestions"]
    assert [s["label"] for s in waiting] == ["The lake near Dayton", "Our lake"]
    assert site.owner.post(f"/api/photos/{site.first}/approve", json={"ids": [s["id"] for s in waiting]}).status_code == 400
    assert decide(site.owner, waiting[0]).status_code == 200
    after = detail(site.owner, site.first)
    assert after["description"] == tags(site.library / "Undated/scan_0147.jpg")["XMP-dc:Description"] == "The lake near Dayton"
    assert [s["status"] for s in after["suggestions"]] == ["approved", "pending"]  # what Ray wrote is not lost


def test_album_details_and_comments(site):
    url = f"/api/albums/{site.album}"
    assert site.owner.patch(url, json={"details": " Summers at the lake "}).status_code == 200
    assert site.carol.patch(url, json={"details": "x"}).status_code in (403, 404)
    first = comment(site.carol, site.album, "Who took these?", place="albums").json()["id"]
    comment(site.owner, site.album, "Grandpa", first, "albums")
    album = site.ray.get(url).json()
    assert album["details"] == "Summers at the lake" and [c["text"] for c in album["comments"]] == ["Who took these?", "Grandpa"]
    assert not detail(site.ray, site.first)["comments"]
    assert site.ray.get("/api/library").json()["albums"][0]["new"] == site.ray.get("/api/alerts").json()["comments"] == 2
    site.ray.post(url + "/comments/seen", json={"last": first + 1})
    assert site.ray.get("/api/library").json()["albums"][0]["new"] == 0

    other = site.owner.post("/api/albums", json={"name": "Private"}).json()["id"]
    assert site.carol.get(f"/api/albums/{other}").status_code == 404
    assert comment(site.carol, other, "x", place="albums").status_code == 404
    comment(site.owner, other, "Only for me", place="albums")
    assert site.ray.get("/api/alerts").json() == {"messages": 0, "comments": 0}
    assert site.owner.delete(url).status_code == 200
    assert site.owner.get(url).status_code == 404


def test_comments_from_before_become_messages(site):
    """They used to wait for approval, and approving one added it to the description."""
    ids = [site.first, site.second]
    with sqlite3.connect(site.data / "photocollab.db") as con:
        con.executemany("INSERT INTO suggestions (photo_id, user_id, kind, value, status, created_at) VALUES (?, ?, 'comment', ?, ?, ?)",
                        [(photo, site.users["Carol"], json.dumps(text), status, time.time()) for photo, text, status in
                         ((ids[0], "Grüße", "approved"), (ids[0], "No", "declined"), (ids[1], "Wait", "pending"))])
    con.close()
    for _ in range(2):  # a second start changes nothing more
        app = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    owner = TestClient(app, headers=HEADERS)
    owner.post("/api/login", json={"username": "Owner", "password": "long enough"})
    assert [(c["text"], c["by"], c["new"]) for c in detail(owner, ids[0])["comments"]] == [("Grüße", "Carol", False), ("No", "Carol", False)]
    assert [(c["text"], c["new"]) for c in detail(owner, ids[1])["comments"]] == [("Wait", True)]  # not looked at yet
    assert not detail(owner, ids[0])["suggestions"] and owner.get("/api/library").json()["review"] == 0


def test_everyone_downloads_the_full_photo_of_what_they_see(site):
    path = f"/api/photos/{site.first}/file"
    whole = (site.library / "Undated/scan_0147.jpg").read_bytes()
    for person in (site.owner, site.carol, site.ray):
        answer = person.get(path, headers={"Accept-Encoding": "gzip"})
        assert answer.content == whole and 'filename="scan_0147.jpg"' in answer.headers["content-disposition"]
    # one that was broken off goes on where it was
    rest = site.carol.get(path, headers={"Range": "bytes=100-", "If-Range": answer.headers["etag"]})
    assert rest.status_code == 206 and rest.content == whole[100:]

    hidden = site.ids["19811225_091500_sc.jpg"]
    for path in (f"/api/photos/{hidden}/file", f"/api/photos/{hidden}/file/x.jpg", f"/api/photos/{hidden}/file?v=1"):
        assert site.carol.get(path).status_code == 404 and site.client(None).get(path).status_code == 401
    site.owner.post("/api/photos/delete", json={"ids": [site.second]})
    assert site.carol.get(f"/api/photos/{site.second}/file").status_code == 404
    site.owner.patch(f"/api/albums/{site.album}", json={"users": [site.users["Ray"]]})
    assert site.carol.get(f"/api/photos/{site.first}/file").status_code == 404


def test_notes_about_people_are_not_given_to_others(site):
    site.owner.post("/api/photos/change", json={"ids": [site.first], "date": SUMMER})
    tag(site.app.state, site.first, "Mary")
    mary = site.owner.get("/api/library").json()["people"][0]["id"]
    note = lambda text: site.owner.put(f"/api/people/{mary}/details", json={"description": text, "links": []}).raise_for_status()
    given = site.data / "given.jpg"
    def download(person):
        answer = person.get(f"/api/photos/{site.first}/file")
        given.write_bytes(answer.content)
        return answer, given.read_bytes()

    note("A secret")
    answer, mine = download(site.carol)
    assert b"secret" not in mine
    written = tags(given)
    assert written["XMP-iptcExt:PersonInImage"] == "Mary" and written["ExifIFD:DateTimeOriginal"] == "1978:07:01 00:00:00"
    with Image.open(given) as one, Image.open(site.library / "1978/07/19780701_000000_sc.jpg") as other:
        assert one.tobytes() == other.tobytes()
    assert download(site.carol)[0].headers["etag"] == answer.headers["etag"]
    assert b"secret" in download(site.owner)[1]
    note("Another secret")
    assert b"secret" not in download(site.carol)[1]
    note("")  # it is still in the file until that is written again
    assert b"secret" not in download(site.carol)[1]
    assert not list((site.data / "cache").glob("*/*.tmp"))


def together(person, ids):
    """The files that someone gets as one zip file, by their names."""
    ready = person.post("/api/photos/download", json={"ids": ids})
    assert ready.status_code == 200, ready.text
    answer = person.get(f"/api/downloads/{ready.json()['key']}", headers={"Accept-Encoding": "gzip"})
    assert answer.headers["content-type"] == "application/zip" and "content-encoding" not in answer.headers
    with zipfile.ZipFile(io.BytesIO(answer.content)) as made:
        assert made.testzip() is None
        return {name: made.read(name) for name in made.namelist()}, ready.json()


def test_several_files_are_downloaded_together(site):
    ids, hidden = [site.first, site.second], site.ids["19811225_091500_sc.jpg"]
    with site.app.state.db.read() as con:
        paths = {row["name"]: site.library / row["path"] for row in con.execute("SELECT name, path FROM photos WHERE id IN (?, ?)", ids)}
    assert len(paths) == 2
    for person in (site.owner, site.carol):
        got, ready = together(person, ids + ids[:1])  # each only once
        assert got == {name: path.read_bytes() for name, path in paths.items()} and ready["size"] == sum(map(len, got.values()))
    # nobody gets what they cannot see, nor what someone else asked for
    assert site.carol.post("/api/photos/download", json={"ids": [*ids, hidden]}).status_code == 404
    assert site.client(None).post("/api/photos/download", json={"ids": ids}).status_code == 401
    key = site.carol.post("/api/photos/download", json={"ids": ids}).json()["key"]
    assert site.owner.get(f"/api/downloads/{key}").status_code == site.owner.get("/api/downloads/x").status_code == 404
    assert site.client(None).get(f"/api/downloads/{key}").status_code == 401
    # what is not there any more by then is named
    site.owner.post("/api/photos/delete", json={"ids": [site.second]})
    with zipfile.ZipFile(io.BytesIO(site.carol.get(f"/api/downloads/{key}").content)) as made:
        assert len(made.namelist()) == 2 and f"Photo {site.second}" in made.read("Not included.txt").decode()


def test_files_downloaded_together_have_the_notes_only_for_the_owner(site):
    tag(site.app.state, site.first, "Mary")
    mary = site.owner.get("/api/library").json()["people"][0]["id"]
    site.owner.put(f"/api/people/{mary}/details", json={"description": "A secret", "links": []}).raise_for_status()
    ids = [site.first, site.second]
    theirs, mine = together(site.carol, ids)[0], together(site.owner, ids)[0]
    assert theirs.keys() == mine.keys() and not any(b"secret" in file for file in theirs.values())
    assert any(b"secret" in file for file in mine.values())
    assert not list((site.data / "cache").glob("*/*.tmp"))


def test_others_can_download_a_file_with_its_details_beside_it(site):
    make_photo(site.source / "box2/old.bmp", 90)
    site.app.state.library.scan()
    old = next(p["id"] for p in site.owner.get("/api/photos").json()["photos"] if p["name"] == "old.bmp")
    site.owner.patch(f"/api/albums/{site.album}", json={"add": [old]})
    tag(site.app.state, old, "Mary")
    mary = site.owner.get("/api/library").json()["people"][0]["id"]
    site.owner.put(f"/api/people/{mary}/details", json={"description": "A secret", "links": []}).raise_for_status()
    whole = (site.source / "box2/old.bmp").read_bytes()
    assert site.carol.get(f"/api/photos/{old}/file").content == whole == together(site.carol, [old, site.first])[0]["old.bmp"]


def test_files_with_the_same_name_are_all_in_the_zip_file(tmp_path):
    for number in "123":
        (tmp_path / number).write_bytes(number.encode() * 3_000_000)
    files = [(name, (tmp_path / number).open("rb")) for name, number in (("a.jpg", "1"), ("A.jpg", "2"), ("a.jpg", "3"))]
    parts = list(bundle.zipped([*files, ("b.jpg", None)], "Gone:"))
    assert max(map(len, parts)) < 2_000_000 and all(file.closed for _, file in files)  # never a whole file in memory
    with zipfile.ZipFile(io.BytesIO(b"".join(parts))) as made:
        assert made.namelist() == ["a.jpg", "A (2).jpg", "a (3).jpg", "Not included.txt"]
        assert made.read("a (3).jpg") == b"3" * 3_000_000 and "b.jpg" in made.read("Not included.txt").decode()


def test_little_is_sent(site):
    page = site.owner.get("/")
    scripts = [part.split('"')[0] for part in page.text.split('src="')[1:]] + [part.split('"')[0] for part in page.text.split('href="')[1:]]
    kept = [file for file in scripts if "?v=" in file]
    assert len(kept) == 3 and page.headers["cache-control"] == "no-cache"
    for file in kept:
        answer = site.owner.get("/" + file)
        assert "immutable" in answer.headers["cache-control"]
        assert len(answer.content) < 1000 or answer.headers["content-encoding"] == "gzip"
        assert site.owner.get("/" + file.split("?")[0] + "?v=other").headers["cache-control"] == "no-cache"
    assert site.owner.get("/api/library").headers["content-encoding"] == "gzip"
    assert "content-encoding" not in site.owner.get(f"/api/photos/{site.first}/image").headers


def test_the_maker_of_an_album_writes_its_details(site):
    album = site.carol.post("/api/albums", json={"name": "Mine", "add": [site.first]}).json()["id"]
    url = f"/api/albums/{album}"
    assert site.carol.patch(url, json={"details": "My favourites"}).status_code == 200
    assert site.carol.get(url).json()["details"] == "My favourites" and site.owner.get(url).json()["details"] == ""
    approve_albums(site)
    assert site.ray.get(url).status_code == 404 and comment(site.ray, album, "Hi", place="albums").status_code == 404
    site.owner.patch(url, json={"users": [site.users["Ray"]]})
    assert site.ray.get(url).json()["details"] == "My favourites"
    assert site.ray.patch(url, json={"details": "x"}).status_code == 403
    comment(site.carol, album, "Look", place="albums")
    assert site.ray.get("/api/alerts").json() == {"messages": 0, "comments": 1}
    site.carol.patch(url, json={"details": "Changed"})  # others do not see it until the owner agrees
    assert site.ray.get(url).json()["details"] == site.owner.get(url).json()["details"] == "My favourites"
    approve_albums(site)
    assert site.ray.get(url).json()["details"] == "Changed"


def test_the_size_of_the_file_is_shown(site):
    path = site.library / "Undated/scan_0147.jpg"
    assert detail(site.owner, site.first)["bytes"] == detail(site.carol, site.first)["bytes"] == path.stat().st_size
    path.unlink()
    assert detail(site.owner, site.first)["bytes"] is None  # the rest can still be seen


@pytest.mark.parametrize("size", [(3000, 2000), (2000, 3000), (700, 500), (4000, 9)])
def test_a_photo_opened_smaller_looks_the_same(site, tmp_path, size):
    across = np.linspace(0, 6, size[0]) + np.linspace(0, 4, size[1])[:, None]
    shades = np.stack([np.sin(across * step) * 100 + 128 for step in (1, 2, 3)], 2).astype(np.uint8)
    exif = Image.Exif()
    exif[0x0112] = 6  # it was scanned sideways
    Image.fromarray(shades).save(site.library / "turned.jpg", quality=95, exif=exif)
    whole = Image.fromarray(shades).rotate(-90, expand=True)
    whole.thumbnail((1000, 1000))
    with Image.open(site.app.state.library.picture(999, "turned.jpg", "medium")) as made:
        assert made.size == whole.size
        if min(made.size) > 2:  # WebP itself blurs the colours of a picture this narrow
            assert np.abs(np.asarray(made.convert("RGB"), int) - np.asarray(whole, int)).mean() < 4
