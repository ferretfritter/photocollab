"""The owner can see exactly what went wrong with a file."""
import json
import os
import shutil
import subprocess

import pytest

from photocollab import metadata, problems
from photocollab.config import Config
from photocollab.main import create_app

from .test_app import detail, make_photo, site  # noqa: F401


def failed(site):
    return site.owner.get("/api/library").json()["failed"]["files"]


def one(site, problem):
    return site.owner.get("/api/problem", params={"kind": problem["kind"], "ref": problem["ref"]}).json()


def test_a_file_that_was_not_copied_says_exactly_why(site):
    (problem,) = failed(site)
    assert problem["file"] == "broken.jpg" and "details" not in problem  # the list is asked for all the time, so it stays short
    found = one(site, problem)
    assert found["why"] == "The file is damaged or is not really a photo." and found["at"] and "replace it" in found["tip"]
    assert found["details"].startswith("UnidentifiedImageError: cannot identify image file")
    assert site.owner.get("/api/problems").json() == {"files": [problem]}

    (site.source / "broken.jpg").unlink()
    make_photo(site.source / "broken.jpg", 77)
    site.app.state.library.retry_failed()
    site.app.state.library.scan()
    assert failed(site) == []
    assert site.owner.get("/api/problem", params={"kind": "copy", "ref": "broken.jpg"}).status_code == 404


def test_only_the_owner_sees_errors(site):
    for path in ("/api/problems", "/api/problem?kind=copy&ref=broken.jpg"):
        assert site.carol.get(path).status_code == 403 and site.client(None).get(path).status_code == 401
    (site.library / "Undated/scan_0147.jpg").unlink()
    answer = site.carol.get(f"/api/photos/{site.first}/image?size=large")
    assert answer.status_code == 500 and answer.json() == {"detail": "The file is missing."}
    assert "problems" not in detail(site.carol, site.first) and "failed" not in site.carol.get("/api/library").json()


def test_a_photo_that_cannot_be_shown_is_a_problem_until_it_can(site):
    file = site.library / "Undated/scan_0147.jpg"
    kept = file.read_bytes()
    file.unlink()
    assert site.owner.get(f"/api/photos/{site.first}/image?size=large").status_code == 500
    (problem,) = detail(site.owner, site.first)["problems"]
    assert problem in failed(site)
    found = one(site, problem)
    assert (found["what"], found["why"], found["original"]) == ("Could not be shown", "The file is missing.", "box2/scan_0147.jpg")
    assert "FileNotFoundError" in found["details"] and str(file) in found["details"]
    file.write_bytes(kept)
    assert site.owner.get(f"/api/photos/{site.first}/image?size=large").status_code == 200
    assert detail(site.owner, site.first)["problems"] == []


def test_a_change_that_cannot_be_written_says_exactly_why(site, monkeypatch):
    def fail(*_, **__):
        raise metadata.MetadataError("Error: Bad format (0) for IFD0 entry 3")
    monkeypatch.setattr(metadata, "write", fail)
    answer = site.owner.post("/api/photos/change", json={"ids": [site.first], "description": "Lake"})
    assert answer.status_code == 400 and "could not be written" in answer.json()["detail"]
    problem = answer.json()["problem"]
    assert problem["file"] == "scan_0147.jpg" and problem["photo"] == site.first
    assert "MetadataError: Error: Bad format (0) for IFD0 entry 3" in problem["details"]
    assert "problem" not in site.owner.post("/api/albums", json={"name": " "}).json()  # not about a file

    def full(*_, **__):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(shutil, "copyfile", full)
    answer = site.owner.post("/api/photos/change", json={"ids": [site.first], "description": "Lake"}).json()
    assert "The disk is full." in answer["problem"]["why"] and "Make room" in answer["problem"]["tip"]
    assert detail(site.owner, site.first)["description"] == ""


def test_a_photo_of_a_task_says_exactly_why(site, monkeypatch):
    def slow(*_, **__):
        raise subprocess.TimeoutExpired("exiftool", 120)
    monkeypatch.setattr(metadata, "write", slow)
    task = site.owner.post("/api/tasks/change", json={"ids": [site.first, site.second], "add_person": "Mary"}).json()["task"]
    site.app.state.tasks.look()
    (now,) = site.owner.get("/api/library").json()["tasks"]
    assert now["failed"] == 2 and site.owner.get(f"/api/problems?task={task}").json()["files"] == now["problems"]
    found = one(site, now["problems"][0])
    assert "It took too long" in found["why"] and "TimeoutExpired" in found["details"] and found["at"] and found["file"] == "scan_0147.jpg"
    monkeypatch.undo()
    site.owner.post(f"/api/tasks/{task}/retry")
    site.app.state.tasks.look()
    assert site.owner.get("/api/problem", params=now["problems"][0]).status_code == 404


def test_people_that_were_not_written_say_exactly_why(site, monkeypatch):
    site.owner.post("/api/photos/change", json={"ids": [site.first], "add_person": "Mary"})
    mary = site.owner.get("/api/library").json()["people"][0]["id"]
    site.owner.put(f"/api/people/{mary}/details", json={"description": "Baker", "links": []})

    def fail(*_, **__):
        raise metadata.MetadataError("no")
    monkeypatch.setattr(metadata, "write", fail)
    site.app.state.writer.look()
    problem = next(p for p in failed(site) if p["kind"] == "write")
    assert problem["why"] == "no" and one(site, problem)["details"] == "MetadataError: no"


def test_photos_whose_tags_cannot_be_read_are_listed_and_copied_later(tmp_path, monkeypatch):
    make_photo(tmp_path / "photos/one.jpg", 9, ["-XMP-iptcExt:PersonInImage=Mary"])
    make_photo(tmp_path / "photos/two.jpg", 99, ["-XMP-iptcExt:PersonInImage=Mary"])
    app = create_app(Config(source=tmp_path / "photos", data=tmp_path / "data", scan_minutes=0))
    read = metadata.read

    def fail(paths):
        if any(path.name == "one.jpg" for path in paths):
            raise subprocess.TimeoutExpired("exiftool", 120)
        return read(paths)
    monkeypatch.setattr(metadata, "read", fail)
    app.state.library.scan()
    with app.state.db.read() as con:
        (problem,) = problems.listed(con)
        assert con.execute("SELECT count(*) FROM photo_people").fetchone()[0] == 1  # the other one is complete
    assert (problem["kind"], problem["file"], problem["why"]) == ("copy", "one.jpg", "It took too long, so PhotoCollab gave up.")
    monkeypatch.undo()
    app.state.library.retry_failed()
    app.state.library.scan()
    with app.state.db.read() as con:
        assert problems.listed(con) == [] and con.execute("SELECT count(*) FROM photo_people").fetchone()[0] == 2


def test_older_photos_whose_tags_cannot_be_read_are_listed(site, monkeypatch):
    with site.app.state.db.write() as con:
        con.execute("UPDATE photos SET people_found = NULL WHERE id = ?", (site.first,))

    def fail(_):
        raise metadata.MetadataError("no")
    monkeypatch.setattr(metadata, "read", fail)
    site.app.state.library.scan()
    assert [p["ref"] for p in failed(site) if p["kind"] == "read"] == [str(site.first)]
    monkeypatch.undo()
    site.app.state.library.scan()
    assert not [p for p in failed(site) if p["kind"] == "read"]


@pytest.mark.skipif(os.getuid() == 0, reason="root can open everything")
def test_folders_that_cannot_be_opened_are_listed(site):
    make_photo(site.source / "locked/one.jpg", 10)
    (site.source / "locked").chmod(0)
    site.app.state.library.scan()
    problem = next(p for p in failed(site) if p["kind"] == "folder")
    assert problem["file"] == "locked" and "PermissionError" in one(site, problem)["details"]
    (site.source / "locked").chmod(0o755)
    site.app.state.library.scan()
    assert not [p for p in failed(site) if p["kind"] == "folder"]


def test_names_that_cannot_be_read_are_listed(site):
    with open(os.fsencode(site.source) + b"/caf\xe9.jpg", "wb") as file:
        file.write(b"x")
    site.app.state.library.scan()
    problem = next(p for p in failed(site) if p["kind"] == "look")
    assert "characters" in problem["why"] and one(site, problem)["file"] == "caf\\udce9.jpg"


def test_work_that_stops_says_why_without_the_log(site, monkeypatch):
    def fail():
        raise RuntimeError("out of luck")
    monkeypatch.setattr(site.app.state.library, "_redate", fail)
    site.app.state.library.scan()
    scan = site.owner.get("/api/library").json()["scan"]
    assert scan["error"] == "The scan stopped early." and "RuntimeError: out of luck" in scan["details"] and scan["failed_at"]
    assert json.dumps(scan)
