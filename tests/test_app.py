import io
import json
import os
import sqlite3
import subprocess
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photocollab import dates, maps, metadata, places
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


def suggest(client, photo_id, kind, value):
    return client.post(f"/api/photos/{photo_id}/suggestions/{kind}", json={"value": value})


def decide(client, suggestion, approve=True, value=None):
    return client.post(f"/api/suggestions/{suggestion['id']}/decide", json={"approve": approve, "value": value})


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


def test_suggest_approve_and_undo(site):
    assert suggest(site.carol, site.first, "date", SUMMER).status_code == 200
    suggest(site.ray, site.first, "date", {"k": "month", "y": 1979, "m": 7})
    suggest(site.carol, site.first, "comment", "The dock.\n-Artist=<b>&")
    suggest(site.ray, site.first, "person", "Uncle Frank")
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
    assert [s["kind"] for s in review] == ["comment", "person"]  # the other date was set aside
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
    suggest(site.carol, site.first, "comment", "Not sure")
    date, comment = detail(site.owner, site.first)["suggestions"]
    assert decide(site.owner, date, value={"k": "day", "y": 1978, "m": 2, "d": 30}).status_code == 400
    assert decide(site.owner, date, value={"k": "month", "y": 1978, "m": 8}).json()["path"].startswith("1978/08/")
    before = (site.library / "1978/08/19780801_000000_sc.jpg").read_bytes()
    assert decide(site.owner, comment, approve=False).status_code == 200
    assert decide(site.owner, comment).status_code == 404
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
    for path in (f"/api/photos/{hidden}", f"/api/photos/{hidden}/image", f"/api/photos/{hidden}/image?size=large"):
        assert site.carol.get(path).status_code == 404
        assert site.client(None).get(path).status_code == 401
    assert suggest(site.carol, hidden, "comment", "hello").status_code == 404
    assert site.carol.get(f"/api/photos/{site.first}/image").status_code == 200
    assert site.carol.get(f"/api/photos/{site.first}/file").status_code == 403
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
             ("post", "/api/users", {"username": "x", "password": "long enough"}), ("post", "/api/albums", {"name": "x"}),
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
    site.owner.post("/api/photos/change", json={"ids": [site.first, site.second], "add_person": "Jun"})
    site.owner.post("/api/photos/change", json={"ids": [site.second], "add_person": "June"})
    people = {p["name"]: p["id"] for p in site.owner.get("/api/library").json()["people"]}
    joined = site.owner.patch(f"/api/people/{people['Jun']}", json={"name": "June"}).json()["id"]
    assert site.owner.get("/api/library").json()["people"] == [{"id": joined, "name": "June", "count": 2, "face": None}]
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
    assert seen["location"] is None and place_tags(file) == (None,) * 6
    assert site.owner.post(f"/api/photos/{site.first}/approve",
                           json={"ids": [s["id"] for s in seen["suggestions"]]}).status_code == 400
    change = decide(site.owner, seen["suggestions"][0]).json()["change"]
    assert place_tags(file) == (39.75895, -84.19161, None, "Dayton", "Ohio", "United States")
    assert [s["status"] for s in detail(site.owner, site.first)["suggestions"]] == ["approved", "declined"]

    second = site.owner.post("/api/photos/change", json={"ids": [site.first], "location": HOUSE}).json()["changes"]
    assert place_tags(file) == (39.7, -84.2, "Grandma's house", None, None, None)
    assert detail(site.owner, site.first)["location"]["pin"].startswith("Near ")
    assert site.owner.get("/api/library").json()["places"] == [{"name": "Grandma's house", "count": 1, "lat": 39.7, "lon": -84.2}]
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
    suggest(site.carol, site.first, "comment", "The dock")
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
    seen = {"name": "Grandma's house", "count": 2, "lat": 39.7, "lon": -84.2}
    assert site.carol.get("/api/library").json()["places"] == [seen]  # nothing of the photo that is not shared
    assert site.owner.get("/api/library").json()["places"][0]["count"] == 3
    drawn = site.carol.get("/api/places/map", params={"lat": 39.7, "lon": -84.2})
    assert drawn.json()["title"] == "Ohio" and "max-age" in drawn.headers["cache-control"]
    assert site.carol.get("/api/places/map", params={"lat": 99, "lon": 0}).status_code == 400
    assert site.carol.get("/api/places/map", params={"lat": "nan", "lon": 0}).status_code == 400
    assert site.client(None).get("/api/places/map", params={"lat": 1, "lon": 1}).status_code == 401


def test_profiles(site):
    me = site.carol.get("/api/me").json()["user"]
    assert me["username"] == "Carol" and me["first_name"] == me["email"] == "" and me["picture"] is None and me["can_suggest"]
    suggest(site.carol, site.first, "comment", "Hello")
    assert detail(site.ray, site.first)["suggestions"][0]["by"] == "Carol"
    new = {"first_name": " Carol  Ann ", "middle_name": "Marie", "last_name": "Lee", "email": "carol@example.com"}
    assert site.carol.patch("/api/me", json={**new, "role": "owner", "can_comment": False}).status_code == 200
    me = site.carol.get("/api/me").json()["user"]
    assert me["first_name"] == "Carol Ann" and me["email"] == "carol@example.com"
    assert me["role"] == "relative" and me["can_comment"]  # these are the owner's to change
    seen = detail(site.ray, site.first)
    assert seen["suggestions"][0]["by"] == "Carol Ann Lee"
    assert "example.com" not in json.dumps(seen) and "Marie" not in json.dumps(seen)
    assert next(u for u in site.owner.get("/api/users").json() if u["username"] == "Carol")["email"] == "carol@example.com"
    for bad in ({"email": "carol"}, {"email": "a@b.c\nx@y.z"}, {"first_name": "x" * 101}):
        assert site.carol.patch("/api/me", json=bad).status_code == 400
    site.carol.patch("/api/me", json={"email": "", "first_name": "", "last_name": ""})
    assert site.carol.get("/api/me").json()["user"]["email"] == ""
    assert detail(site.ray, site.first)["suggestions"][0]["by"] == "Carol"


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
        assert suggest(site.carol, site.first, kind, value).status_code == 403
        assert suggest(site.ray, site.first, kind, value).status_code == 200
    assert suggest(site.carol, site.first, "comment", "Hi").status_code == 200
    site.owner.patch(carol, json={"can_suggest": True, "can_comment": False})
    assert suggest(site.carol, site.first, "date", SUMMER).status_code == 200
    assert suggest(site.carol, site.first, "comment", "Hi").status_code == 403

    other = site.owner.post("/api/albums", json={"name": "Other"}).json()["id"]
    site.owner.patch(f"/api/albums/{other}", json={"add": [i for i in site.ids.values() if i not in (site.first, site.second)][:1]})
    site.owner.patch(carol, json={"albums": [other, 999]})
    assert [a["id"] for a in site.carol.get("/api/library").json()["albums"]] == [other]
    assert [a["id"] for a in site.ray.get("/api/library").json()["albums"]] == [site.album]
    assert site.carol.get(f"/api/photos/{site.first}").status_code == 404
    site.owner.patch(carol, json={"albums": []})
    assert site.carol.get("/api/library").json()["all"] == 0
    assert site.carol.patch(f"/api/users/{site.users['Ray']}", json={"can_comment": False}).status_code == 403


def test_accounts_from_before_profiles_keep_working(site):
    with sqlite3.connect(site.app.state.db.path) as con:
        for column in ("first_name", "middle_name", "last_name", "email", "picture", "can_suggest", "can_comment"):
            con.execute(f"ALTER TABLE users DROP COLUMN {column}")
        con.execute("DROP TABLE user_pictures")
    con.close()
    app = create_app(Config(source=site.source, data=site.data, scan_minutes=0))
    carol = TestClient(app, headers=HEADERS)
    assert carol.post("/api/login", json={"username": "carol", "password": "long enough"}).status_code == 200
    me = carol.get("/api/me").json()["user"]
    assert me["can_suggest"] and me["can_comment"] and me["last_name"] == ""
    assert suggest(carol, site.first, "date", SUMMER).status_code == 200
