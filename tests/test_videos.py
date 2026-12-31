"""Videos are copied in, played, dated, placed, talked about and downloaded like photos, and what they show never changes."""
import hashlib
import os
import subprocess
import time

import cv2
import numpy as np
import pytest
from PIL import Image

from photocollab import metadata, playing, videos
from photocollab.library import Library

from .test_app import SUMMER, detail, site, suggest, tags  # noqa: F401
from .test_inbox import at_once, drop, left, look  # noqa: F401
from .test_restarts import database, folder, import_photos, in_child, start, stopped_everywhere, write_details  # noqa: F401

LAKE = {"name": "The lake", "lat": 39.5, "lon": -84.25}


def make_video(path, shade=120, written=(), size=(64, 48), seconds=3, dark=0):
    """A video that starts with some `dark` seconds and then shows a bright box on a dark side."""
    path.parent.mkdir(parents=True, exist_ok=True)
    made = path.with_name("making.mp4")
    film = cv2.VideoWriter(str(made), cv2.VideoWriter_fourcc(*"mp4v"), 10, size)
    for number in range(seconds * 10):
        frame = np.zeros((size[1], size[0], 3), np.uint8)
        if number >= dark * 10:
            frame[:, size[0] // 2:] = (shade, 255, number)
        film.write(frame)
    film.release()
    os.replace(made, path)
    if written:
        subprocess.run(["exiftool", "-q", "-m", "-overwrite_original", *written, path], check=True)
    os.utime(path, (time.time() - 60,) * 2)


def pictures(path):
    """What a video shows, from its first to its last picture."""
    film, found = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG), hashlib.sha256()
    count = 0
    while (read := film.read())[0]:
        found.update(read[1].tobytes())
        count += 1
    return count, found.hexdigest()


def number_of(site, original):
    return next(p["id"] for p in site.owner.get("/api/photos").json()["photos"] if detail(site.owner, p["id"])["original"] == original)


@pytest.fixture
def film(site):
    make_video(site.source / "tapes/lake.mp4")
    site.app.state.library.scan()
    video = number_of(site, "tapes/lake.mp4")
    site.owner.patch(f"/api/albums/{site.album}", json={"add": [video]})
    return video


def test_copied_in_and_shown(site, film):
    shown = detail(site.owner, film)
    assert (shown["width"], shown["height"], round(shown["seconds"]), shown["name"]) == (64, 48, 3, "lake.mp4")
    assert detail(site.owner, site.first)["seconds"] is None
    listed = {p["id"]: p["seconds"] for p in site.owner.get("/api/photos").json()["photos"]}
    assert round(listed[film]) == 3 and listed[site.first] is None
    assert [p["id"] for p in site.carol.get("/api/photos?view=videos").json()["photos"]] == [film]
    site.owner.patch(f"/api/albums/{site.album}", json={"users": [site.users["Carol"]]})
    assert [client.get("/api/library").json()["videos"] for client in (site.owner, site.carol, site.ray)] == [1, 1, 0]
    assert site.ray.get("/api/photos?view=videos").json()["photos"] == []
    for size in ("thumb", "medium", "large"):
        assert site.carol.get(f"/api/photos/{film}/image?size={size}").headers["content-type"] == "image/webp"
    assert "5 photos" not in site.app.state.library.status["note"] and "1 video in" in site.app.state.library.status["note"]


def test_played_in_parts(site, film):
    whole = (site.library / "Undated/lake.mp4").read_bytes()
    for client in (site.owner, site.carol):
        part = client.get(f"/api/photos/{film}/video", headers={"Range": "bytes=100-199", "Accept-Encoding": "gzip"})
        assert part.status_code == 206 and part.content == whole[100:200] and part.headers["content-type"] == "video/mp4"
        assert client.get(f"/api/photos/{film}/video", headers={"Accept-Encoding": "gzip"}).headers["content-length"] == str(len(whole))
    assert site.owner.get(f"/api/photos/{site.first}/video").status_code == 404
    assert site.client(None).get(f"/api/photos/{film}/video").status_code == 401
    site.owner.patch(f"/api/albums/{site.album}", json={"remove": [film]})
    assert site.carol.get(f"/api/photos/{film}/video").status_code == 404
    with site.app.state.db.read() as con:  # watching is not a download
        assert not con.execute("SELECT 1 FROM actions WHERE kind = 'download'").fetchone()


def test_details_are_written_into_the_copy(site, film):
    original = (site.source / "tapes/lake.mp4").read_bytes()
    before = pictures(site.source / "tapes/lake.mp4")
    site.owner.post("/api/photos/change", json={"ids": [film], "date": SUMMER, "location": LAKE, "description": "Ánna swims"})
    path = site.library / "1978/07/19780701_000000_sc.mp4"
    assert path.exists() and not (site.library / "Undated/lake.mp4").exists()  # at once, before the file is written
    site.app.state.writer.look()
    said = tags(path)
    assert said["XMP-photoshop:DateCreated"] and said["XMP-exif:DateTimeOriginal"] == "1978:07:01 00:00:00"
    assert said["Keys:CreationDate"].startswith("1978:07:01 12:00:00") and said["Keys:Description"] == said["XMP-dc:Description"] == "Ánna swims"
    assert said["Keys:GPSCoordinates"] == said["UserData:GPSCoordinates"] and "39 deg 30'" in said["Keys:GPSCoordinates"]
    assert said["XMP-iptcCore:Location"] == "The lake" and "Approximate date: Summer 1978" in str(said["XMP-dc:Subject"])
    assert pictures(path) == before and original == (site.source / "tapes/lake.mp4").read_bytes()
    download = site.owner.get(f"/api/photos/{film}/file")
    assert download.content == path.read_bytes() and "19780701_000000_sc.mp4" in download.headers["content-disposition"]

    site.owner.post("/api/photos/change", json={"ids": [film], "clear_date": True, "clear_location": True})
    given = site.owner.get(f"/api/photos/{film}/file")  # which is written first if it was not yet
    path = site.library / "Undated/lake.mp4"
    assert given.content == path.read_bytes() and pictures(path) == before
    assert not {"XMP-exif:DateTimeOriginal", "Keys:CreationDate", "Keys:GPSCoordinates", "UserData:GPSCoordinates",
                "XMP-iptcCore:Location"} & set(tags(path))


def test_users_talk_about_and_suggest(site, film):
    assert site.carol.post(f"/api/photos/{film}/comments", json={"text": "That is our boat"}).status_code == 200
    assert suggest(site.carol, film, "date", {"k": "year", "y": 1980}).status_code == 200
    waiting = detail(site.owner, film)
    assert waiting["comments"] and waiting["date"] is None and detail(site.carol, film)["date"] == {"k": "year", "y": 1980}
    assert site.owner.post(f"/api/suggestions/{waiting['suggestions'][0]['id']}/decide", json={"approve": True}).status_code == 200
    site.app.state.writer.look()
    assert (site.library / "1980/01/19800101_000000_sc.mp4").exists()
    assert site.carol.get(f"/api/photos/{film}/file").status_code == 200


def test_what_the_file_says(site):
    here = ["-Keys:GPSCoordinates=39.5, -84.25", "-Keys:Description=At the lake"]
    make_video(site.source / "a/phone.mp4", 10, [*here, "-Keys:Make=Apple", "-Keys:CreationDate=2016:07:04 21:30:05-04:00"])
    make_video(site.source / "a/exported.m4v", 20, ["-Keys:CreationDate=2016:07:04 21:30:05-04:00"])
    make_video(site.source / "1975/07/tape.m4v", 30)
    site.app.state.library.scan()
    phone, exported, tape = (detail(site.owner, number_of(site, name)) for name in ("a/phone.mp4", "a/exported.m4v", "1975/07/tape.m4v"))
    assert phone["date"] == {"k": "day", "y": 2016, "m": 7, "d": 4, "t": "21:30:05"} and phone["description"] == "At the lake"
    assert (phone["location"]["lat"], phone["location"]["lon"]) == (39.5, -84.25)
    assert exported["date"] is None and tape["date"] == {"k": "month", "y": 1975, "m": 7}
    site.owner.post("/api/photos/change", json={"ids": [phone["id"]], "description": "At home"})  # and the rest stays
    site.app.state.writer.look()
    said = tags(site.library / phone["folder"] / phone["name"])
    assert said["Keys:Description"] == "At home" and "39 deg 30'" in said["Keys:GPSCoordinates"]


def test_faces_are_only_for_photos(site, film):
    with site.app.state.db.read() as con:
        assert not con.execute(f"SELECT 1 {site.app.state.finder.WAITING} AND id = ?", (film,)).fetchone()
    assert "not in videos" in site.owner.post(f"/api/photos/{film}/faces", json={"x": .1, "y": .1, "w": .5, "h": .5}).json()["detail"]
    assert site.owner.post(f"/api/photos/{film}/faces/search").status_code == 400


def test_bad_videos_say_why(site):
    (site.source / "fake.mp4").write_bytes(b"#EXTM3U\nhttp://example.com/a.ts\n")
    make_video(site.source / "cut.mp4", 50)
    whole = (site.source / "cut.mp4").read_bytes()
    (site.source / "cut.mp4").write_bytes(whole[:len(whole) // 3])
    for name in ("fake.mp4", "cut.mp4"):
        os.utime(site.source / name, (time.time() - 60,) * 2)
    site.app.state.library.scan()
    failed = {one["file"]: one["why"] for one in site.owner.get("/api/library").json()["failed"]["files"]}
    assert "not really a video" in failed["fake.mp4"] and "video is damaged" in failed["cut.mp4"]


def test_the_still_picture(tmp_path):
    make_video(tmp_path / "dark.mp4", dark=2, seconds=10)
    with videos.still(tmp_path / "dark.mp4") as image:
        assert image.size == (64, 48) and max(image.getpixel((50, 20))) > 150  # not the black start
    subprocess.run(["exiftool", "-q", "-m", "-overwrite_original", "-Rotation=90", tmp_path / "dark.mp4"], check=True)
    assert videos.still(tmp_path / "dark.mp4").size == Library.preview(tmp_path / "dark.mp4")[:2] == (48, 64)


def test_moved_in(site, drop):
    make_video(drop / "party.mp4")
    look(site)
    assert left(drop) == [] and detail(site.owner, number_of(site, "party.mp4"))["seconds"]


def test_stopped_while_a_video_changes(folder, tmp_path):
    make_video(folder / "photos/party.mp4")
    before = pictures(folder / "photos/party.mp4")
    import_photos(start(folder))
    video = database(folder).execute("SELECT id FROM photos WHERE seconds IS NOT NULL").fetchone()[0]

    def change(copy):
        state = start(copy)
        with state.library.change() as con:
            state.library.snapshot(con, video)
            state.library.update(con, video, date={"k": "year", "y": 1980})
        write_details(state)

    def whole(copy):
        library = copy / "data/library"
        rows = database(copy).execute("SELECT * FROM photos").fetchall()
        assert {row["path"] for row in rows} == {str(p.relative_to(library)) for p in library.rglob("*") if p.is_file()}
        row = next(row for row in rows if row["id"] == video)
        assert not row["unwritten"] and not row["replacing"] and pictures(library / row["path"]) == before
        written = metadata._run(["-s3", "-XMP-exif:DateTimeOriginal", str(library / row["path"])]).strip()
        assert written == ("1980:01:01 00:00:00" if row["date"] else "")

    stopped_everywhere(folder, tmp_path, change, whole)


# ---- MKV files, which need a copy that browsers can play --------------------

def make_mkv(path, *options, shade=120, seconds=3):
    """An MKV file with sound, recorded as `options` for FFmpeg say."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([playing.program(), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=64x48:rate=10:duration={seconds},hue=h={shade}",
                    "-f", "lavfi", "-i", f"sine=duration={seconds}", *(options or ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")),
                    "-metadata", "title=Private", str(path)], check=True)
    os.utime(path, (time.time() - 60,) * 2)


@pytest.fixture
def mkv(site):
    make_mkv(site.source / "tapes/lake.mkv")
    site.app.state.library.scan()
    video = number_of(site, "tapes/lake.mkv")
    site.owner.patch(f"/api/albums/{site.album}", json={"add": [video], "users": [site.users["Carol"]]})
    return video


def test_mkv_plays_from_a_copy(site, mkv):
    original = (site.source / "tapes/lake.mkv").read_bytes()
    shown = detail(site.carol, mkv)
    assert (shown["width"], shown["height"], round(shown["seconds"]), shown["name"], shown["playing"]) == (64, 48, 3, "lake.mkv", "waiting")
    assert site.carol.get(f"/api/photos/{mkv}/video").status_code == 404
    assert site.owner.get("/api/library").json()["playing"]["left"] == 1
    assert site.carol.get(f"/api/photos/{mkv}/video/state").json() == {"playing": "waiting"} and site.app.state.playing.wanted == mkv
    assert site.ray.get(f"/api/photos/{mkv}/video/state").status_code == 404
    site.app.state.playing.look()
    assert site.carol.get(f"/api/photos/{mkv}/video/state").json() == {"playing": "ready"}
    copy = site.app.state.library.copy_to_play(mkv)
    part = site.carol.get(f"/api/photos/{mkv}/video", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.headers["content-type"] == "video/mp4" and part.content == copy.read_bytes()[100:200]
    assert pictures(copy) == pictures(site.source / "tapes/lake.mkv") and b"Private" not in copy.read_bytes()
    for client in (site.owner, site.carol):
        assert client.get(f"/api/photos/{mkv}/file").content == original
    assert site.owner.get("/api/library").json()["playing"]["left"] == 0

    site.owner.post("/api/photos/delete", json={"ids": [mkv]})
    assert site.owner.post("/api/tasks/erase", json={"ids": [mkv]}).status_code == 200
    site.app.state.tasks.look()
    assert not copy.exists() and not list(site.library.rglob("*lake*"))


def test_mkv_details_go_beside_it(site, mkv):
    original = (site.source / "tapes/lake.mkv").read_bytes()
    site.app.state.playing.look()
    site.owner.post("/api/photos/change", json={"ids": [mkv], "date": SUMMER, "location": LAKE, "description": "Ánna swims"})
    site.app.state.writer.look()
    path = site.library / "1978/07/19780701_000000_sc.mkv"
    said = tags(metadata.sidecar(path))
    assert said["XMP-exif:DateTimeOriginal"] == "1978:07:01 00:00:00" and said["XMP-dc:Description"] == "Ánna swims"
    assert said["XMP-iptcCore:Location"] == "The lake" and path.read_bytes() == original
    assert detail(site.owner, mkv)["playing"] == "ready"  # the same copy still does
    site.owner.post("/api/photos/change", json={"ids": [mkv], "clear_date": True, "clear_location": True})
    site.app.state.writer.look()
    path = site.library / "Undated/lake.mkv"
    said = tags(metadata.sidecar(path))
    assert said["XMP-dc:Description"] == "Ánna swims" and not {"XMP-exif:DateTimeOriginal", "XMP-iptcCore:Location"} & set(said)
    assert path.read_bytes() == original and [p.name for p in site.library.rglob("*.xmp")] == ["lake.mkv.xmp"]


@pytest.mark.parametrize("options", [
    ("-c:v", "mpeg2video", "-flags", "+ildct+ilme", "-c:a", "ac3"), ("-c:v", "libx264", "-pix_fmt", "yuv422p10le", "-c:a", "flac"),
    ("-c:v", "mpeg4", "-an"), ("-c:v", "libx265", "-x265-params", "log-level=none", "-c:a", "libmp3lame")])
def test_what_browsers_do_not_know_is_converted(tmp_path, options):
    make_mkv(tmp_path / "film.mkv", *options)
    playing.make(tmp_path / "film.mkv", tmp_path / "film.mp4")
    made = subprocess.run([playing.program(), "-hide_banner", "-i", tmp_path / "film.mp4"], capture_output=True, text=True).stderr
    assert "Video: hevc (Main) (hvc1" in made if "libx265" in options else "Video: h264 (High) (avc1" in made and "yuv420p" in made
    assert ("Audio:" in made) == ("-an" not in options) and ("Audio: mp3" in made or "Audio: aac" in made or "-an" in options)
    assert pictures(tmp_path / "film.mp4")[0] == 30


def test_a_copy_that_cannot_be_made_says_why(site, mkv, monkeypatch):
    def fail(*_):
        raise playing.NotConverted("cannot read the pictures in this video")
    with monkeypatch.context() as broken:
        broken.setattr(playing, "make", fail)
        site.app.state.playing.look()
    assert detail(site.owner, mkv)["playing"] == "failed"
    failed = site.owner.get("/api/library").json()["failed"]["files"]
    assert "The video is damaged, or was recorded in a way that PhotoCollab does not know." in [one["why"] for one in failed]
    site.app.state.library.retry_failed()
    site.app.state.playing.look()
    assert detail(site.owner, mkv)["playing"] == "ready"


def test_stopped_while_an_mkv_changes(folder, tmp_path):
    make_mkv(folder / "photos/party.mkv", seconds=1)
    original = (folder / "photos/party.mkv").read_bytes()
    import_photos(start(folder))
    video = database(folder).execute("SELECT id FROM photos WHERE seconds IS NOT NULL").fetchone()[0]

    def change(copy):
        state = start(copy)
        with state.library.change() as con:
            state.library.snapshot(con, video)
            state.library.update(con, video, date={"k": "year", "y": 1980})
        write_details(state)
        state.playing.look()

    def whole(copy):
        library = copy / "data/library"
        rows = database(copy).execute("SELECT * FROM photos").fetchall()
        row = next(row for row in rows if row["id"] == video)
        assert {str(p.relative_to(library)) for p in library.rglob("*") if p.is_file()} - {row["path"] + ".xmp"} == {row["path"] for row in rows}
        assert not row["unwritten"] and not row["replacing"] and (library / row["path"]).read_bytes() == original
        if row["date"]:
            assert tags(metadata.sidecar(library / row["path"]))["XMP-exif:DateTimeOriginal"] == "1980:01:01 00:00:00"
        copies = [p for p in (copy / "data/cache").rglob("*") if "play" in p.name]
        assert all(p.suffix == ".mp4" and pictures(p)[0] == 10 for p in copies)

    stopped_everywhere(folder, tmp_path, change, whole)
