import os
import shutil
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from photocollab.config import Config
from photocollab.faces import Face
from photocollab.main import create_app

from .test_app import HEADERS, make_photo
from .test_restarts import Contents, Faces


@pytest.fixture
def site(tmp_path):
    for i, name in enumerate(("1978-07-01.jpg", "beach.jpg", "lake.jpg")):
        make_photo(tmp_path / "photos" / name, 20 + 10 * i)
    app = create_app(Config(source=tmp_path / "photos", data=tmp_path / "data", scan_minutes=0))
    app.state.finder.engine, app.state.contents.engine = Faces(), Contents()
    owner, carol = TestClient(app, headers=HEADERS), TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    app.state.library.scan()
    app.state.contents.look()
    app.state.finder.look()
    album = owner.post("/api/albums", json={"name": "Lake"}).json()["id"]
    user = owner.post("/api/users", json={"username": "carol", "password": "long enough"}).json()["id"]
    owner.patch(f"/api/albums/{album}", json={"users": [user], "add": [1, 2, 3]})
    carol.post("/api/login", json={"username": "carol", "password": "long enough"})
    return app.state, owner, carol, album, tmp_path


def shown(who, **where):
    return {p["id"] for p in who.get("/api/photos", params=where).json()["photos"]}


def erase(site, ids):
    response = site[1].post("/api/tasks/erase", json={"ids": ids})
    site[0].tasks.look()
    return response


def test_deleted_photos_are_left_out_and_restored_whole(site):
    state, owner, carol, album, _ = site
    owner.post("/api/photos/change", json={"ids": [1, 2], "add_person": "Mary", "location": {"name": "Lake", "lat": 1, "lon": 2}})
    carol.post("/api/photos/1/suggestions/comment", json={"value": "The old boat"})
    before = owner.get("/api/photos/1").json()
    overview = owner.get("/api/library").json()

    assert owner.post("/api/photos/delete", json={"ids": [1, 1, 99]}).json() == {"ids": [1]}
    assert owner.post("/api/photos/delete", json={"ids": [1]}).json() == {"ids": []}
    for who in (owner, carol):
        assert shown(who) == shown(who, view="album", value=str(album)) == {2, 3}
        library = who.get("/api/library").json()
        assert (library["all"], library["albums"][0]["count"], library["people"][0]["count"], library["places"][0]["count"],
                library["review"]) == (2, 2, 1, 1, 0)
        assert library["people"][0]["face"] != overview["people"][0]["face"] or overview["people"][0]["face"] is None
        assert 1 not in shown(who, q="boat") | shown(who, q="Mary") | shown(who, view="review")
        assert who.get("/api/faces/1").status_code == 404
        assert who.post("/api/photos/1/suggestions/comment", json={"value": "x"}).status_code == 404
    assert owner.post("/api/photos/change", json={"ids": [1], "description": "x"}).status_code == 404
    assert owner.get("/api/library").json()["deleted"] == 1 and "deleted" not in carol.get("/api/library").json()
    assert shown(owner, view="deleted") == {1} and carol.get("/api/photos", params={"view": "deleted"}).status_code == 404
    assert owner.get("/api/photos/1").json()["deleted"] and owner.get("/api/photos/1/image").status_code == 200
    assert carol.get("/api/photos/1").status_code == carol.get("/api/photos/1/image").status_code == 404

    owner.post("/api/photos/restore", json={"ids": [1]})
    assert owner.get("/api/photos/1").json() == before
    assert owner.get("/api/library").json()["albums"] == overview["albums"] and shown(carol) == {1, 2, 3}


def test_only_the_owner_deletes(site):
    _, _, carol, _, _ = site
    for path in ("photos/delete", "photos/restore", "tasks/erase", "tasks/change"):
        assert carol.post(f"/api/{path}", json={"ids": [1]}).status_code == 403


def test_deleting_for_good(site):
    state, owner, _, _, folder = site
    owner.post("/api/photos/change", json={"ids": [3], "add_person": "Mary"})
    last_face = max(f["id"] for f in owner.get("/api/photos/3").json()["faces"])
    path = folder / "data/library" / owner.get("/api/photos/3").json()["folder"] / owner.get("/api/photos/3").json()["name"]
    assert path.exists() and erase(site, [3]).status_code == 404  # not deleted before
    owner.post("/api/photos/delete", json={"ids": [3]})
    assert erase(site, [3, 99]).status_code == 200
    assert not path.exists() and not list((folder / "data/cache").rglob("3-*")) and (folder / "photos/lake.jpg").exists()
    assert owner.get("/api/photos/3").status_code == 404 and owner.get("/api/library").json()["people"] == []

    shutil.copy(folder / "photos/lake.jpg", folder / "photos/again.jpg")
    make_photo(folder / "photos/new.jpg", 90)
    os.utime(folder / "photos/again.jpg", (time.time() - 60,) * 2)
    with state.db.write() as con:
        con.execute("DELETE FROM seen_files")
    state.library.scan()
    state.finder.look()
    assert shown(owner) == {1, 2, 4}  # the new one does not get the old number
    assert min(f["id"] for f in owner.get("/api/photos/4").json()["faces"]) > last_face


def test_naming_everyone_skips_deleted_photos_until_they_are_back(site):
    state, owner, _, _, _ = site
    owner.post("/api/photos/delete", json={"ids": [2]})
    face = owner.get("/api/photos/1").json()["faces"][0]["id"]
    assert owner.post(f"/api/faces/{face}/name", json={"name": "Mary"}).status_code == 200
    assert owner.get("/api/photos/2").json()["people"] == []
    owner.post("/api/photos/restore", json={"ids": [2]})
    state.finder.look()
    assert owner.get("/api/photos/2").json()["people"] == ["Mary"]


def test_deleted_while_looking_for_faces(site):
    """A photo that goes away in the middle does not stop the job."""
    state, owner, _, _, folder = site
    make_photo(folder / "photos/new.jpg", 90)
    make_photo(folder / "photos/new2.jpg", 95)
    state.library.scan()

    class Slow(Faces):
        def find(self, path):
            if 4 in shown(owner):
                owner.post("/api/photos/delete", json={"ids": [4]})
                erase(site, [4])
            return [Face(.1, .2, .2, .3, 100, np.eye(8, dtype=np.float32)[0])]

    state.finder.engine = Slow()
    state.finder.look()
    assert shown(owner) == {1, 2, 3, 5} and len(owner.get("/api/photos/5").json()["faces"]) == 1
