import json
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageOps

from photocollab import metadata, models
from photocollab.config import Config
from photocollab.db import Database
from photocollab.faces import SURE, Engine, Face, FaceFinder
from photocollab.main import create_app
from tests.test_app import HEADERS, decide, detail, make_photo, suggest, tag, tags

MODELS = Path(__file__).parent.parent / "models"
SAMPLES = Path(__file__).parent / "faces"  # official NASA and White House portraits, both in the public domain
MARY, JUN = np.eye(8)[0], np.eye(8)[1]


def like(look, other, alike):
    return alike * look + (1 - alike**2) ** .5 * other


class PretendEngine:
    """Finds the faces that a test put in a photo, which it tells apart by their color."""

    processor = {"gpu": None, "why": None}
    length = 8

    def __init__(self, looks):
        self.looks, self.more, self.drawn = looks, [], None

    def find(self, path):
        with Image.open(path) as image:
            shade = round(image.convert("RGB").getpixel((5, 5))[0] / 20)
        return [Face(.1 + .3 * i, .2, .2, .3, 100 + shade, np.asarray(look, np.float32))
                for i, look in enumerate(self.looks.get(shade, []))]

    def find_more(self, path):
        return self.find(path) + self.more

    def look_at(self, path, box):
        return self.drawn and Face(*box, 100, np.asarray(self.drawn, np.float32))


@pytest.fixture
def site(tmp_path):
    looks = {1: [MARY], 2: [like(MARY, np.eye(8)[2], .9), JUN], 3: [like(MARY, np.eye(8)[3], .9)], 5: [np.eye(8)[4]]}
    for shade in range(1, 7):
        make_photo(tmp_path / f"photos/{shade}.jpg", shade * 20)
    app = create_app(Config(source=tmp_path / "photos", data=tmp_path / "data", scan_minutes=0))
    app.state.library.scan()
    finder = app.state.finder
    finder.engine = PretendEngine(looks)
    owner, carol = TestClient(app, headers=HEADERS), TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    ids = {int(p["name"].split(".")[0]): p["id"] for p in owner.get("/api/photos").json()["photos"]}
    album = owner.post("/api/albums", json={"name": "Lake"}).json()["id"]
    user = owner.post("/api/users", json={"username": "Carol", "password": "long enough"}).json()["id"]
    owner.patch(f"/api/albums/{album}", json={"add": [ids[1], ids[2]], "users": [user]})
    carol.post("/api/login", json={"username": "Carol", "password": "long enough"})
    return SimpleNamespace(app=app, looks=looks, finder=finder, owner=owner, carol=carol, ids=ids, source=tmp_path / "photos",
                           library=tmp_path / "data/library")


def faces(client, photo_id):
    return detail(client, photo_id)["faces"]


def name(site, face, who):
    """Name a face everywhere, and wait for its other photos."""
    response = site.owner.post(f"/api/faces/{face['id']}/name", json={"name": who})
    site.app.state.tasks.look()
    return response


def undo_task(site, task):
    assert site.owner.post(f"/api/tasks/{task}/undo").status_code == 200
    site.app.state.tasks.look()


def test_naming_a_face_names_it_everywhere_and_can_be_undone(site):
    tag(site.app.state, site.ids[2], "Mary")  # tagged before faces existed
    site.finder.look()
    assert detail(site.owner, site.ids[2])["people"] == ["Mary"]
    listed = site.owner.get("/api/faces").json()
    assert [f["photos"] for f in listed["faces"]] == [3, 1, 1] and listed["total"] == 3
    face = faces(site.owner, site.ids[1])[0]
    assert face["photos"] == 3 and not face["name"]
    assert site.owner.get("/api/photos", params={"view": "face", "value": face["id"]}).json()["total"] == 3
    shown = site.owner.get("/api/photos", params={"view": "face", "value": face["id"]}).json()["photos"]
    assert {p["id"]: p["face"]["id"] for p in shown} == {site.ids[s]: faces(site.owner, site.ids[s])[0]["id"] for s in (1, 2, 3)}
    assert "face" not in site.owner.get("/api/photos").json()["photos"][0]
    assert site.owner.get(f"/api/faces/{face['id']}/image").headers["content-type"] == "image/webp"

    done = name(site, face, "mary").json()
    assert len(done["changes"]) == 1 and site.owner.get("/api/library").json()["tasks"][0]["said"] == "Named mary in 3 photos."
    write_waiting(site)
    for shade in (1, 2, 3):
        assert detail(site.owner, site.ids[shade])["people"] == ["Mary"]
        assert tags(site.library / f"Undated/{shade}.jpg")["XMP-iptcExt:PersonInImage"] == "Mary"
    person = site.owner.get("/api/library").json()["people"][0]
    assert person["count"] == 3 and person["face"]
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == ["Mary", None]

    undo_task(site, done["task"])
    assert [detail(site.owner, site.ids[s])["people"] for s in (1, 2, 3)] == [[], ["Mary"], []]
    assert faces(site.owner, site.ids[1])[0]["photos"] == 3
    assert "XMP-iptcExt:PersonInImage" not in tags(site.library / "Undated/1.jpg")


def test_new_photos_of_a_named_person_are_tagged(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    site.looks[8] = [like(MARY, np.eye(8)[5], .8)]
    site.looks[9] = [like(MARY, np.eye(8)[6], .5)]
    make_photo(site.source / "new.jpg", 160)
    make_photo(site.source / "unsure.jpg", 180)
    site.app.state.library.scan()
    site.finder.look()
    ids = {p["name"]: p["id"] for p in site.owner.get("/api/photos").json()["photos"]}
    assert detail(site.owner, ids["new.jpg"])["people"] == ["Mary"]
    write_waiting(site)
    assert tags(site.library / "Undated/new.jpg")["XMP-iptcExt:PersonInImage"] == "Mary"
    unsure = detail(site.owner, ids["unsure.jpg"])
    assert not unsure["people"] and unsure["faces"][0]["guess"] == "Mary"  # it asks instead


def test_taking_a_name_off_sticks(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    site.owner.post("/api/photos/change", json={"ids": [site.ids[3]], "remove_person": "Mary"})
    site.finder._join_groups()
    face = faces(site.owner, site.ids[3])[0]
    assert not face["name"] and not face["guess"] and face["photos"] == 1
    assert detail(site.owner, site.ids[3])["people"] == [] and detail(site.owner, site.ids[1])["people"] == ["Mary"]
    assert name(site, face, "June").status_code == 200
    assert name(site, face, "Ann").status_code == 400
    assert detail(site.owner, site.ids[3])["people"] == ["June"]


def test_changing_a_face_in_one_photo_leaves_the_others(site):
    site.finder.look()
    only = lambda face, who: site.owner.post(f"/api/faces/{face['id']}/name", json={"name": who, "only": True}).json()["changes"]
    people = lambda: [detail(site.owner, site.ids[s])["people"] for s in (1, 2, 3)]

    first = only(faces(site.owner, site.ids[1])[0], "Ann")  # without a name yet
    while site.finder._join_groups():
        pass
    site.finder.look()
    assert people() == [["Ann"], [], []]
    rest = faces(site.owner, site.ids[3])[0]
    assert rest["photos"] == 2 and rest["guess"] == "Ann"
    site.owner.post("/api/undo", json={"ids": first})
    assert people() == [[], [], []] and faces(site.owner, site.ids[1])[0]["photos"] == 3

    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    changed = only(faces(site.owner, site.ids[2])[0], "June")  # with a name already
    assert people() == [["Mary"], ["June"], ["Mary"]]
    write_waiting(site)
    assert tags(site.library / "Undated/2.jpg")["XMP-iptcExt:PersonInImage"] == "June"
    while site.finder._join_groups():
        pass
    site.finder.look()
    assert people() == [["Mary"], ["June"], ["Mary"]]
    assert only(faces(site.owner, site.ids[2])[0], "june") == []
    site.looks[8] = [MARY]
    make_photo(site.source / "new.jpg", 160)
    site.app.state.library.scan()
    site.finder.look()
    new = next(p["id"] for p in site.owner.get("/api/photos").json()["photos"] if p["name"] == "new.jpg")
    assert detail(site.owner, new)["people"] == ["Mary"]
    site.owner.post("/api/undo", json={"ids": changed})
    assert people() == [["Mary"]] * 3


def test_a_name_suggested_in_one_photo_is_for_that_photo(site):
    site.finder.look()
    face = faces(site.carol, site.ids[1])[0]
    site.carol.post(f"/api/photos/{site.ids[1]}/suggestions/person", json={"value": "Mary", "face": face["id"]})
    suggestion = detail(site.owner, site.ids[1])["suggestions"][0]
    assert not suggestion["everywhere"]
    assert decide(site.owner, suggestion).json()["task"] is None
    site.finder._join_groups()
    site.finder.look()
    assert [detail(site.owner, site.ids[s])["people"] for s in (1, 2, 3)] == [["Mary"], [], []]


def test_saying_no_to_a_guess(site):
    away = np.eye(8)
    site.looks.update({3: [like(MARY, away[3], .48)], 6: [like(MARY, away[3], .49)]})  # one unsure group of two photos
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    face = lambda shade: faces(site.owner, site.ids[shade])[0]
    listed = lambda: [f["guess"] for f in site.owner.get("/api/faces").json()["faces"] if f["photos"] == 2]
    reject = lambda shade, everyone: site.owner.post(f"/api/faces/{face(shade)['id']}/reject",
                                                    json={"name": "mary", "everyone": everyone}).json()["ids"]
    assert face(3)["photos"] == 2 and face(3)["guess"] == face(6)["guess"] == "Mary" and listed() == ["Mary"]
    assert site.carol.post(f"/api/faces/{face(3)['id']}/reject", json={"name": "Mary"}).status_code == 403

    ids = reject(3, False)  # in one photo
    assert face(3)["guess"] is None and face(6)["guess"] == "Mary" and listed() == ["Mary"]
    assert len(name(site, face(6), "Mary").json()["changes"]) == 1  # the others do not include it
    assert detail(site.owner, site.ids[3])["people"] == []
    site.finder._catch_up()
    assert detail(site.owner, site.ids[3])["people"] == []
    site.owner.post("/api/photos/change", json={"ids": [site.ids[6]], "remove_person": "Mary"})
    assert face(6)["guess"] is None and face(3)["guess"] is None
    site.owner.post("/api/faces/unreject", json={"ids": ids, "name": "Mary"})
    assert face(3)["guess"] == "Mary"


def test_saying_no_for_every_photo_of_a_face(site):
    site.looks.update({3: [like(MARY, np.eye(8)[3], .48)], 6: [like(MARY, np.eye(8)[3], .49)]})
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    first = faces(site.owner, site.ids[3])[0]
    ids = site.owner.post(f"/api/faces/{first['id']}/reject", json={"name": "Mary", "everyone": True}).json()["ids"]
    assert len(ids) == 2 and not faces(site.owner, site.ids[6])[0]["guess"]
    # Even if they become alike, the group is not joined to her or tagged.
    with site.app.state.db.write() as con:
        con.execute("UPDATE faces SET look = ? WHERE id IN (?, ?)", (np.asarray(MARY, np.float32).tobytes(), *ids))
    while site.finder._join_groups():
        pass
    site.finder._catch_up()
    assert [detail(site.owner, site.ids[s])["people"] for s in (3, 6)] == [[], []]
    done = name(site, first, "Mary").json()  # typing the name anyway still works
    assert len(done["changes"]) == 1 and detail(site.owner, site.ids[6])["people"] == ["Mary"]
    undo_task(site, done["task"])
    assert not faces(site.owner, site.ids[3])[0]["guess"]


def test_going_through_the_faces_to_confirm(site):
    site.looks.update({3: [like(MARY, np.eye(8)[3], .48)], 6: [like(MARY, np.eye(8)[5], .49), np.eye(8)[6]]})
    site.finder.look()
    ids = site.ids

    def waiting(who, guesses=False):
        result = who.get("/api/faces/photos", params={"guesses": guesses}).json()["ids"]
        listed = who.get("/api/photos", params={"view": "unnamed", "value": "guesses" if guesses else ""}).json()
        assert [p["id"] for p in listed["photos"]] == result and listed["total"] == len(result)
        if not guesses:
            assert who.get("/api/library").json()["unnamed"] == len(result)
        return result

    assert sorted(waiting(site.owner)) == sorted(ids[s] for s in (1, 2, 3, 5, 6)) and waiting(site.owner, True) == []
    name(site, faces(site.owner, ids[1])[0], "Mary")  # also in photo 2, where someone else has no name yet
    assert waiting(site.owner)[:2] == waiting(site.owner, True) and set(waiting(site.owner, True)) == {ids[3], ids[6]}
    assert sorted(waiting(site.owner)[2:]) == [ids[2], ids[5]]

    face = faces(site.owner, ids[3])[0]
    site.owner.post(f"/api/faces/{face['id']}/reject", json={"name": "Mary"})
    assert waiting(site.owner, True) == [ids[6]] and ids[3] in waiting(site.owner)
    hidden = site.owner.post(f"/api/faces/{face['id']}/hide", json={"group": False}).json()["ids"]  # a stranger
    assert ids[3] not in waiting(site.owner)
    site.owner.post("/api/faces/show", json={"ids": hidden})
    assert ids[3] in waiting(site.owner)

    assert waiting(site.carol) == [ids[2]]  # only what is shared, until a name is suggested
    jun = next(f for f in faces(site.carol, ids[2]) if not f["name"])
    assert site.carol.post(f"/api/photos/{ids[2]}/suggestions/person",
                           json={"value": "Jun", "face": jun["id"]}).status_code == 200
    assert waiting(site.carol) == [] and ids[2] in waiting(site.owner)


def test_removing_a_face_from_a_photo(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")  # in photos 1, 2 and 3
    mary = next(f for f in faces(site.owner, site.ids[2]) if f["name"])
    assert site.carol.post(f"/api/faces/{mary['id']}/remove").status_code == 403
    changes = site.owner.post(f"/api/faces/{mary['id']}/remove").json()["changes"]
    assert len(changes) == 1 and detail(site.owner, site.ids[2])["people"] == []
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == [None]  # only the other face is left
    assert detail(site.owner, site.ids[1])["people"] == detail(site.owner, site.ids[3])["people"] == ["Mary"]
    site.finder._catch_up()
    site.finder.look()
    assert len(faces(site.owner, site.ids[2])) == 1 and detail(site.owner, site.ids[2])["people"] == []

    site.owner.post("/api/undo", json={"ids": changes})
    site.owner.post("/api/faces/show", json={"ids": [mary["id"]]})
    assert {f["name"] for f in faces(site.owner, site.ids[2])} == {"Mary", None}
    assert detail(site.owner, site.ids[2])["people"] == ["Mary"]

    stranger = faces(site.owner, site.ids[5])[0]  # without a name there is nothing to change in the file
    assert site.owner.post(f"/api/faces/{stranger['id']}/remove").json() == {"changes": []}
    assert faces(site.owner, site.ids[5]) == []
    assert site.ids[5] not in site.owner.get("/api/faces/photos").json()["ids"]


@pytest.mark.parametrize("everyone", [False, True])
def test_after_a_wrong_name_no_more_are_suggested(site, everyone):
    names = ["Mary", "June", "Bob"]
    unsure = sum(w * np.eye(8)[i] for w, i in zip((.45, .43, .41, .665), range(4)))
    site.looks.clear()
    site.looks.update({1: [np.eye(8)[0]], 2: [np.eye(8)[1]], 4: [np.eye(8)[2]], 5: [unsure]})
    site.finder.look()
    for shade, person in zip((1, 2, 4), names):
        name(site, faces(site.owner, site.ids[shade])[0], person)
    face = lambda: faces(site.owner, site.ids[5])[0]
    listed = lambda: [f["guess"] for f in site.owner.get("/api/faces").json()["faces"]]
    reject = lambda: site.owner.post(f"/api/faces/{face()['id']}/reject", json={"name": face()["guess"], "everyone": everyone}).json()
    waiting = lambda guesses: site.owner.get("/api/faces/photos", params={"guesses": guesses}).json()["ids"]

    assert face()["guess"] == "Mary" and listed() == ["Mary"] and waiting(True) == [site.ids[5]]
    wrong = reject()
    assert face()["guess"] is None and listed() == [None]
    site.finder._catch_up()
    assert face()["name"] is None
    assert waiting(True) == [] and waiting(False) == [site.ids[5]]  # it can still be named by hand
    site.owner.post("/api/faces/unreject", json={"ids": wrong["ids"], "name": "Mary"})
    assert face()["guess"] == "Mary"
    reject()
    assert len(name(site, face(), "Bob").json()["changes"]) == 1


def test_clearing_all_suggested_names(site):
    away = np.eye(8)
    site.looks.update({3: [like(MARY, away[3], .48)], 5: [away[4]], 6: []})
    site.finder.look()
    ids = site.ids
    name(site, faces(site.owner, ids[1])[0], "Mary")  # also names her in photo 2 by itself
    tag(site.app.state, ids[5], "Bob")  # the only face there may be Bob
    face = lambda shade: faces(site.owner, ids[shade])[0]
    guessed = lambda: set(site.owner.get("/api/faces/photos", params={"guesses": True}).json()["ids"])
    listed = lambda: {f["guess"] for f in site.owner.get("/api/faces").json()["faces"]} - {None}
    quiet = lambda: site.owner.get("/api/library").json()["quiet"]
    with site.app.state.db.read() as con:
        named = lambda: [tuple(row) for row in con.execute("SELECT id, person_id FROM faces WHERE person_id IS NOT NULL")]
        before = named()
        assert guessed() == {ids[3], ids[5]} and listed() == {"Mary"} and quiet() == 0 and len(before) == 2

        assert site.carol.post("/api/faces/quiet").status_code == site.carol.delete("/api/faces/quiet").status_code == 403
        assert "quiet" not in site.carol.get("/api/library").json()
        assert site.owner.post("/api/faces/quiet").status_code == 200
        assert guessed() == listed() == set() and face(3)["guess"] is face(5)["guess"] is None
        assert quiet() == 3 and named() == before
    assert {ids[3], ids[5]} <= set(site.owner.get("/api/faces/photos").json()["ids"])  # still there to name by hand

    # They do not come back by themselves, not even when someone else is named or a photo is looked at again.
    name(site, next(f for f in faces(site.owner, ids[2]) if not f["name"]), "Jun")
    site.finder._catch_up()
    site.finder.find_more(ids[3])
    assert guessed() == listed() == set()
    # A new photo can get suggestions.
    site.looks[7] = [like(MARY, away[6], .48)]
    make_photo(site.source / "7.jpg", 140)
    site.app.state.library.scan()
    site.finder.look()
    new = next(p["id"] for p in site.owner.get("/api/photos").json()["photos"] if p["name"].startswith("7"))
    assert guessed() == {new} and faces(site.owner, new)[0]["guess"] == "Mary"

    assert name(site, face(5), "Bob").status_code == 200 and face(5)["name"] == "Bob"
    assert site.owner.delete("/api/faces/quiet").status_code == 200
    assert guessed() == {ids[3], new} and face(3)["guess"] == "Mary" and quiet() == 0


def test_looking_at_a_photo_again(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    photo, again = site.ids[2], lambda: site.owner.post(f"/api/photos/{site.ids[2]}/faces/search").json()["ids"]
    mary, jun = faces(site.owner, photo)
    site.owner.post(f"/api/faces/{jun['id']}/remove")
    site.finder.engine.more = [Face(.41, .21, .2, .3, 90, np.float32(JUN)),  # where the removed one was
                               Face(.75, .2, .1, .1, 90, np.float32(like(MARY, np.eye(8)[5], .8)))]  # cannot be Mary again
    assert site.carol.post(f"/api/photos/{photo}/faces/search").status_code == 403
    ids = again()
    assert len(ids) == 1 and again() == []
    assert [(f["id"], f["name"]) for f in faces(site.owner, photo)] == [(mary["id"], "Mary"), (ids[0], None)]
    assert detail(site.owner, photo)["people"] == ["Mary"]

    site.finder.engine.more = [Face(.75, .2, .1, .1, 90, np.float32(like(MARY, np.eye(8)[6], .8)))]
    found = site.owner.post(f"/api/photos/{site.ids[5]}/faces/search").json()["ids"]  # here it can be her
    assert next(f for f in faces(site.owner, site.ids[5]) if f["id"] == found[0])["name"] == "Mary"
    assert detail(site.owner, site.ids[5])["people"] == ["Mary"]


def test_drawing_a_face(site):
    draw = lambda shade, **box: site.owner.post(f"/api/photos/{site.ids[shade]}/faces", json={"x": .1, "y": .1, "w": .3, "h": .3} | box)
    recognize = lambda face: site.owner.post(f"/api/faces/{face['id']}/recognize").json()
    early = draw(3, x=.12, y=.2, w=.2).json()  # before the photo was looked at
    assert recognize(early) == {"clear": False, "name": None, "guess": None}
    site.finder.look()
    assert [f["id"] for f in faces(site.owner, site.ids[3])] == [early["id"]]  # the same face is not added again
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    assert faces(site.owner, site.ids[3])[0]["guess"] is None
    assert len(name(site, early, "Ann").json()["changes"]) == 1 and detail(site.owner, site.ids[3])["people"] == ["Ann"]
    assert draw(3, x=.13, y=.21, w=.2).status_code == 400 and draw(4, w=.001).status_code == 400
    assert site.carol.post(f"/api/photos/{site.ids[2]}/faces", json={"x": .7, "y": .7, "w": .1, "h": .1}).status_code == 403

    site.finder.engine.drawn = list(like(MARY, np.eye(8)[6], .9))
    drawn = draw(4).json()
    assert faces(site.owner, site.ids[4])[0]["name"] is None  # until it is looked at
    assert site.carol.post(f"/api/faces/{drawn['id']}/recognize").status_code in (403, 404)
    assert recognize(drawn) == {"clear": True, "name": "Mary", "guess": None} == recognize(drawn)
    write_waiting(site)
    assert detail(site.owner, site.ids[4])["people"] == ["Mary"]
    assert named(site.library / "Undated/4.jpg") == ["Mary"] and named(site.library / "Undated/3.jpg") == ["Ann"]
    site.finder.engine.drawn = list(like(MARY, np.eye(8)[7], .48))
    unsure = draw(6).json()
    assert recognize(unsure) == {"clear": True, "name": None, "guess": "Mary"}
    site.finder._catch_up()
    assert [f["id"] for f in faces(site.owner, site.ids[6])] == [unsure["id"]]


def test_taking_back_a_drawn_face(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    site.finder.engine.drawn = list(like(MARY, np.eye(8)[6], .9))
    before = site.owner.get("/api/faces").json()
    draw = lambda: site.owner.post(f"/api/photos/{site.ids[4]}/faces", json={"x": .1, "y": .2, "w": .2, "h": .3}).json()
    drawn = draw()
    assert site.owner.post(f"/api/faces/{drawn['id']}/recognize").json()["name"] == "Mary"
    write_waiting(site)
    assert detail(site.owner, site.ids[4])["people"] == ["Mary"]
    assert site.carol.delete(f"/api/faces/{drawn['id']}").status_code == 403
    assert site.owner.delete(f"/api/faces/{drawn['id']}").status_code == 200
    write_waiting(site)
    assert detail(site.owner, site.ids[4])["people"] == faces(site.owner, site.ids[4]) == []
    assert named(site.library / "Undated/4.jpg") == [] and site.owner.get("/api/faces").json() == before
    site.looks[4] = [like(MARY, np.eye(8)[7], .9)]  # there is a face after all
    found = site.owner.post(f"/api/photos/{site.ids[4]}/faces/search").json()["ids"]
    assert len(found) == 1 and found[0] > drawn["id"]
    site.owner.delete(f"/api/faces/{found[0]}")
    assert draw()["id"] > found[0]


def test_a_typed_name_does_not_wait_for_recognition(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    write_waiting(site)
    engine, file = site.finder.engine, site.library / "Undated/4.jpg"
    engine.drawn = list(like(MARY, np.eye(8)[6], .9))
    site.finder.engine = None  # it has not even started
    drawn = site.owner.post(f"/api/photos/{site.ids[4]}/faces", json={"x": .1, "y": .2, "w": .2, "h": .3}).json()["id"]
    before = file.read_bytes()
    assert site.owner.post(f"/api/faces/{drawn}/name", json={"name": "Ann", "only": True}).status_code == 200
    assert [f["name"] for f in faces(site.owner, site.ids[4])] == ["Ann"] == detail(site.owner, site.ids[4])["people"]
    assert file.read_bytes() == before
    again = FaceFinder(site.finder.config, site.finder.db, site.finder.library)  # after a restart
    again.engine = engine
    again.look()
    write_waiting(site)
    assert named(file) == ["Ann"] == [f["name"] for f in faces(site.owner, site.ids[4])]
    with site.app.state.db.read() as con:
        row = con.execute("SELECT look, unseen, fixed FROM faces WHERE id = ?", (drawn,)).fetchone()
    assert np.frombuffer(row["look"], np.float32) @ MARY > .8 and not row["unseen"] and row["fixed"]
    # What it looks like now helps to find Ann.
    engine.drawn = list(like(np.frombuffer(row["look"], np.float32), np.eye(8)[7], .99))
    other = site.owner.post(f"/api/photos/{site.ids[6]}/faces", json={"x": .1, "y": .2, "w": .2, "h": .3}).json()["id"]
    site.finder.engine = engine
    site.owner.post(f"/api/faces/{other}/recognize")
    assert faces(site.owner, site.ids[4])[0]["name"] == "Ann"

    engine.look_at = lambda path, box: 1 / 0  # and when looking fails, the name stays and it is not tried for ever
    broken = site.owner.post(f"/api/photos/{site.ids[4]}/faces", json={"x": .6, "y": .2, "w": .2, "h": .3}).json()["id"]
    site.owner.post(f"/api/faces/{broken}/name", json={"name": "Bob", "only": True})
    site.finder.look()
    with site.app.state.db.read() as con:
        assert not con.execute("SELECT 1 FROM faces WHERE unseen").fetchone()
    assert detail(site.owner, site.ids[4])["people"] == ["Ann", "Bob"]


def test_a_photo_changed_while_its_file_is_written(site, monkeypatch):
    """Naming does not wait for a file that is being written, and that file is then written again."""
    site.finder.look()
    face, write, done = faces(site.owner, site.ids[1])[0], metadata.write, []

    def meanwhile(path, **contents):
        write(path, **contents)
        if not done:
            done.append(site.owner.post(f"/api/faces/{face['id']}/name", json={"name": "Ann", "only": True}).status_code)

    site.owner.post(f"/api/faces/{face['id']}/name", json={"name": "Mary", "only": True})
    monkeypatch.setattr(metadata, "write", meanwhile)
    site.app.state.writer.look()
    assert done == [200] and named(site.library / "Undated/1.jpg") == []
    write_waiting(site)
    assert named(site.library / "Undated/1.jpg") == ["Ann"] and not list(site.library.rglob(".*"))
    name(site, faces(site.owner, site.ids[2])[1], "June")  # a download has the newest names
    assert b"June" in site.owner.get(f"/api/photos/{site.ids[2]}/file").content


def test_looking_again_goes_before_other_jobs(site):
    """The jobs stop between two photos while someone waits for one photo, and go on after it."""
    engine, done, during, asked = site.finder.engine, [], [], threading.Event()
    find, more = engine.find, engine.find_more

    def slow(path):
        asked.wait(10)
        done.append(path)
        return find(path)

    def again(path):
        asked.set()
        time.sleep(.3)  # the photos that the job was at are finished
        during.append(len(done))
        time.sleep(.3)
        during.append(len(done))
        return more(path)

    job = threading.Thread(target=site.finder.look)
    engine.find, engine.find_more = slow, again
    job.start()
    time.sleep(.2)
    with ThreadPoolExecutor(1) as pool:
        search = pool.submit(lambda: site.owner.post(f"/api/photos/{site.ids[1]}/faces/search"))
        assert search.result(20).status_code == 200
    job.join(20)
    assert not job.is_alive() and len(done) >= 6
    assert during[0] == during[1] <= 4  # nothing new was started meanwhile


def test_only_the_user_changes_a_confirmed_face(site, monkeypatch):
    """Whatever the app does by itself, or for other faces, a face keeps the name that somebody gave it."""
    marys = {shade: [like(MARY, np.eye(8)[i], .9)] for i, shade in enumerate((1, 3, 4, 5, 6), 3)}
    site.looks.clear()
    site.looks.update(marys)
    site.looks[2] = [like(MARY, np.eye(8)[2], .9), JUN]
    site.finder.look()
    face = lambda shade, at=0: faces(site.owner, site.ids[shade])[at]
    only = lambda shade, who, at=0: site.owner.post(f"/api/faces/{face(shade, at)['id']}/name", json={"name": who, "only": True})
    only(3, "Ann")                                           # typed, though everything about the face says Mary
    only(2, "Mary", 1)                                       # and here Mary is the other face
    site.owner.post(f"/api/faces/{face(4)['id']}/remove")    # not wanted at all
    name(site, face(1), "Mary")                              # a whole group, which leaves out all of these
    only(5, "Bob")                                           # a name that the group gave, corrected in one photo

    def state():
        with site.app.state.db.read() as con:
            return {row["id"]: tuple(row) for row in con.execute(
                "SELECT faces.id, photo_id, name, x, y, w, h, hidden FROM faces LEFT JOIN people ON people.id = person_id")}

    confirmed = state()
    people = lambda: {shade: detail(site.owner, site.ids[shade])["people"] for shade in range(1, 7)}
    tagged = people()
    assert tagged == {1: ["Mary"], 2: ["Mary"], 3: ["Ann"], 4: [], 5: ["Bob"], 6: ["Mary"]}

    def unchanged():
        site.finder._catch_up()
        now = state()
        assert {i: now[i] for i in confirmed} == confirmed and people() == tagged

    unchanged()
    for shade in range(1, 7):  # look again, which finds the same faces, here a little to the side
        site.finder.engine.more = [Face(f.x + .02, f.y, f.w, f.h, f.score, f.look) for f in
                                   site.finder.engine.find(site.source / f"{shade}.jpg")]
        assert site.owner.post(f"/api/photos/{site.ids[shade]}/faces/search").json()["ids"] == []
    unchanged()
    with site.app.state.db.write() as con:  # the normal search does every photo again
        con.execute("DELETE FROM face_scans")
    site.finder.look()
    unchanged()
    for same in (.05, .99):  # other limits, as in a later version
        monkeypatch.setattr("photocollab.faces.SAME", same)
        unchanged()
    monkeypatch.undo()
    with site.app.state.db.write() as con:  # another model, or a graphics card, that sees everyone as Mary
        con.execute("UPDATE faces SET look = ?", (np.asarray(MARY, np.float32).tobytes(),))
    unchanged()
    again = FaceFinder(site.finder.config, site.finder.db, site.finder.library)  # a restart
    again.engine = site.finder.engine
    again.look()
    unchanged()
    name(site, face(6), "Mary")  # naming the group again
    unchanged()


def test_nobody_is_named_twice_in_a_photo(site):
    site.finder.look()
    mary, other = faces(site.owner, site.ids[2])
    site.owner.post(f"/api/faces/{other['id']}/name", json={"name": "Mary", "only": True})
    done = name(site, faces(site.owner, site.ids[1])[0], "Mary")
    assert done.status_code == 200 and [detail(site.owner, site.ids[s])["people"] for s in (1, 3)] == [["Mary"]] * 2
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == [None, "Mary"]
    site.finder._catch_up()  # the group is hers now, and this face is still in it
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == [None, "Mary"]


def test_joining_two_people_keeps_their_faces(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    name(site, faces(site.owner, site.ids[2])[1], "Jun")
    people = {p["name"]: p["id"] for p in site.owner.get("/api/library").json()["people"]}
    site.owner.patch(f"/api/people/{people['Mary']}", json={"name": "Maria"})
    site.app.state.tasks.look()
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == ["Maria", "Jun"]
    site.owner.patch(f"/api/people/{people['Jun']}", json={"name": "June"})
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == ["Maria", "June"]


def test_a_relative_suggests_and_the_owner_approves(site):
    site.finder.look()
    face = faces(site.carol, site.ids[1])[0]
    assert face["photos"] == 2  # the third is not shared
    listed = site.carol.get("/api/faces").json()
    assert sorted(f["photos"] for f in listed["faces"]) == [1, 2]
    hidden = faces(site.owner, site.ids[5])[0]
    for path in (f"/api/faces/{hidden['id']}", f"/api/faces/{hidden['id']}/image"):
        assert site.carol.get(path).status_code == 404
    assert site.carol.post(f"/api/faces/{face['id']}/name", json={"name": "Mary"}).status_code == 403
    assert site.carol.post(f"/api/faces/{face['id']}/hide", json={}).status_code == 403
    assert site.carol.post("/api/faces/show", json={"ids": [face["id"]]}).status_code == 403
    sent = {"value": "Mary", "face": hidden["id"], "everywhere": True}
    assert site.carol.post(f"/api/photos/{site.ids[1]}/suggestions/person", json=sent).status_code == 404
    sent["face"] = face["id"]
    assert site.carol.post(f"/api/photos/{site.ids[1]}/suggestions/person", json=sent).status_code == 200

    done = decide(site.owner, detail(site.owner, site.ids[1])["suggestions"][0]).json()
    assert faces(site.owner, site.ids[1])[0]["name"] == "Mary"
    site.app.state.tasks.look()
    assert [detail(site.owner, site.ids[s])["people"] for s in (1, 2, 3)] == [["Mary"]] * 3
    undo_task(site, done["task"])
    assert [detail(site.owner, site.ids[s])["people"] for s in (1, 2, 3)] == [[]] * 3
    assert not faces(site.owner, site.ids[1])[0]["name"]
    assert detail(site.owner, site.ids[1])["suggestions"][0]["status"] == "pending"


def test_a_guess_never_names_someone_a_relative_cannot_see(site):
    site.looks[6] = [like(MARY, np.eye(8)[5], .48)]
    site.finder.look()
    name(site, faces(site.owner, site.ids[6])[0], "Secret")
    assert faces(site.owner, site.ids[1])[0]["guess"] == "Secret"
    assert faces(site.carol, site.ids[1])[0]["guess"] is None


def test_hiding_faces(site):
    site.finder.look()
    face = faces(site.owner, site.ids[1])[0]
    ids = site.owner.post(f"/api/faces/{face['id']}/hide", json={"group": True}).json()["ids"]
    assert len(ids) == 3 and not faces(site.owner, site.ids[1])
    site.looks[8] = [MARY]
    make_photo(site.source / "new.jpg", 160)
    site.app.state.library.scan()
    site.finder.look()
    assert site.owner.get("/api/faces").json()["total"] == 2  # the new one is hidden too
    site.owner.post("/api/faces/show", json={"ids": ids})
    assert faces(site.owner, site.ids[1])[0]["photos"] == 3


def test_groups_join_later_but_never_two_people_in_one_photo(site):
    site.finder.look()
    with site.app.state.db.write() as con:
        con.execute("UPDATE faces SET group_id = id + 100")
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    while site.finder._join_groups():
        pass
    assert [detail(site.owner, site.ids[s])["people"] for s in (1, 2, 3)] == [["Mary"]] * 3
    site.looks[8] = [MARY, like(MARY, np.eye(8)[5], .95)]
    make_photo(site.source / "twins.jpg", 160)
    site.app.state.library.scan()
    site.finder.look()
    twins = next(p["id"] for p in site.owner.get("/api/photos").json()["photos"] if p["name"] == "twins.jpg")
    assert sorted(str(f["name"]) for f in faces(site.owner, twins)) == ["Mary", "None"]


def test_a_large_group_does_not_take_in_someone_a_little_like_all_of_them(site):
    """Someone who shares something with every face of a person, such as a sister, is more like their average than like them."""
    site.looks.clear()
    site.looks.update({shade: [like(MARY, np.eye(8)[shade + 1], .75)] for shade in range(1, 5)})
    site.looks[5] = [like(MARY, np.eye(8)[6], .62)]
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    site.finder._catch_up()
    assert [detail(site.owner, site.ids[s])["people"] for s in range(1, 6)] == [["Mary"]] * 4 + [[]]
    assert faces(site.owner, site.ids[5])[0]["guess"] == "Mary"  # it asks instead


def test_groups_from_before_are_taken_apart_and_names_stay(site):
    site.looks.clear()
    site.looks.update({1: [MARY], 2: [like(MARY, np.eye(8)[2], .9)], 3: [JUN], 4: [like(JUN, np.eye(8)[3], .9)], 5: [np.eye(8)[4]],
                       6: [np.eye(8)[5]]})
    site.finder.look()
    face = lambda shade: faces(site.owner, site.ids[shade])[0]
    ids = {shade: face(shade)["id"] for shade in range(1, 7)}
    with site.app.state.db.write() as con:  # an older version had put them all together and named some
        con.execute("PRAGMA user_version = 0")
        con.execute("UPDATE faces SET group_id = 1")
    for shade in (1, 3):
        with site.app.state.library.change() as con:
            site.app.state.library.name_face(con, con.execute("SELECT * FROM faces WHERE id = ?", (ids[shade],)).fetchone(), "Mary")

    def groups():
        with site.app.state.db.read() as con:
            found = dict(con.execute("SELECT id, group_id FROM faces").fetchall())
        return [found[ids[shade]] for shade in range(1, 7)]

    site.finder._catch_up()
    after = groups()
    assert after[0] == after[1] and after[2] == after[3] and len(set(after)) == 4
    # The named ones keep their name, the ones that are truly alike get it, and the others do not.
    assert [face(shade)["name"] for shade in range(1, 7)] == ["Mary"] * 4 + [None] * 2
    with site.app.state.db.write() as con:  # it happens only once
        con.execute("UPDATE faces SET group_id = ? WHERE id = ?", (after[4], ids[6]))
    site.finder._catch_up()
    assert groups()[5] == after[4]


def test_problems_do_not_stop_the_search(site, monkeypatch):
    def fail(path):
        raise OSError("unreadable")
    monkeypatch.setattr(site.finder.engine, "find", fail)
    site.finder.look()
    monkeypatch.undo()
    with site.app.state.db.read() as con:
        assert con.execute("SELECT count(*) FROM face_scans WHERE problem = 'unreadable'").fetchone()[0] == 6


def test_a_database_from_before_faces_still_opens(site, tmp_path):
    tag(site.app.state, site.ids[1], "Mary")
    suggest(site.carol, site.ids[1], "description", "hello")
    with sqlite3.connect(tmp_path / "data/photocollab.db") as con:
        con.execute("ALTER TABLE suggestions RENAME TO old")
        con.execute("CREATE TABLE suggestions AS SELECT id, photo_id, user_id, kind, value, status, created_at FROM old")
        con.executescript("DROP TABLE old; DROP TABLE face_scans; DROP TABLE faces;")
        before, = con.execute("SELECT before FROM changes").fetchone()
        con.execute("UPDATE changes SET before = ?", (json.dumps({k: v for k, v in json.loads(before).items() if k != "faces"}),))
    app = create_app(Config(source=site.source, data=tmp_path / "data", scan_minutes=0))
    app.state.finder.engine = site.finder.engine
    app.state.finder.look()
    client = TestClient(app, headers=HEADERS)
    client.post("/api/login", json={"username": "Owner", "password": "long enough"})
    photo = detail(client, site.ids[1])
    assert photo["people"] == ["Mary"] and photo["faces"][0]["guess"] == "Mary"  # one tag and one face
    assert len(photo["suggestions"]) == 1
    assert client.post("/api/undo", json={"ids": [1]}).status_code == 200
    assert detail(client, site.ids[1])["people"] == []


@pytest.mark.skipif(not MODELS.exists(), reason="run python photocollab/models.py models")
def test_looking_harder_and_at_a_drawn_box(tmp_path):
    engine = Engine(MODELS)
    with Image.open(SAMPLES / "obama.jpg") as image:
        portrait = image.convert("RGB")
    known = engine.find(SAMPLES / "obama.jpg")[0]
    portrait.thumbnail((round(40 / known.w), 10_000))  # a face of 40 pixels, too small for the normal search
    photo = Image.new("RGB", (4000, 3000), (120, 120, 110))
    photo.paste(portrait, (3000, 1800))
    photo.paste(portrait.rotate(90, expand=True), (300, 300))
    path = tmp_path / "large.jpg"
    photo.save(path, quality=92)
    assert engine.find(path) == []
    assert sorted(face.turn for face in engine.find_more(path)) == [0, 3]

    wide = (known.x - known.w * .15, known.y - known.h * .15, known.w * 1.3, known.h * 1.3)
    drawn = engine.look_at(SAMPLES / "obama.jpg", wide)
    assert drawn.look @ known.look > .9 and (drawn.x, drawn.w) == pytest.approx((wide[0], wide[2]))
    assert engine.look_at(path, (.4, .4, .05, .05)) is None


@pytest.mark.skipif(not MODELS.exists(), reason="run python photocollab/models.py models")
def test_real_faces(tmp_path):
    engine = Engine(MODELS)

    def look(sample, change=lambda image: image):
        with Image.open(SAMPLES / sample) as image:
            changed = change(image)
            changed.save(tmp_path / "a.jpg")
        faces = engine.find(tmp_path / "a.jpg")
        assert len(faces) == 1
        return faces[0]

    first, other = look("collins.jpg"), look("obama.jpg")
    assert first.look @ other.look < .3
    for change in (lambda i: i.convert("L"), lambda i: i.resize((180, 180)), lambda i: i.resize((2400, 2400)),
                   lambda i: Image.blend(i, Image.new("RGB", i.size, (210, 150, 110)), .4)):
        assert first.look @ look("collins.jpg", change).look > .6
    middle = lambda face: (face.x + face.w / 2, face.y + face.h / 2)
    x, y = middle(first)
    for angle, place in ((90, (y, 1 - x)), (180, (1 - x, 1 - y)), (270, (1 - y, x))):  # scanned sideways or upside down
        turned = look("collins.jpg", lambda i: i.rotate(angle, expand=True))
        assert first.look @ turned.look > .9 and turned.turn == 4 - angle // 90
        assert middle(turned) == pytest.approx(place, abs=.03)
    Image.new("RGB", (900, 600), (90, 120, 90)).save(tmp_path / "empty.jpg")
    assert engine.find(tmp_path / "empty.jpg") == []


@pytest.mark.skipif(not MODELS.exists(), reason="run python photocollab/models.py models")
def test_faces_are_found_where_opencv_finds_them():
    """The faces of earlier versions were found by OpenCV itself, and have to stay comparable."""
    engine = Engine(MODELS)
    finder = cv2.FaceDetectorYN.create(str(MODELS / models.FINDER), "", (640, 640), SURE, 0.3, 500)
    portraits = [cv2.imread(str(SAMPLES / name)) for name in ("collins.jpg", "obama.jpg")]
    both = np.zeros((700, 1010, 3), np.uint8)
    both[50:562, 20:532], both[150:650, 580:980] = portraits
    for image in (*portraits, both, cv2.resize(both, (501, 347))):
        finder.setInputSize((image.shape[1], image.shape[0]))
        theirs, ours = finder.detect(image)[1], engine._find(image)
        assert np.sort(ours, 0) == pytest.approx(np.sort(theirs, 0), abs=.1)
        for row in theirs:
            face = engine.straightener.alignCrop(image, row)
            look = engine.straightener.feature(face)[0]
            assert engine._compare(face) @ look / np.linalg.norm(look) > .9999


@pytest.mark.skipif(not MODELS.exists(), reason="run python photocollab/models.py models")
def test_a_graphics_card_gets_two_sizes_of_pictures(tmp_path):
    """And finds the same faces with them."""
    engine, seen = Engine(MODELS), {}

    class Card:
        gpu = "a card"

        def __init__(self, name, model):
            self.name, self.model = name, model

        def run(self, outputs, inputs):
            seen.setdefault(self.name, set()).add(inputs["input"].shape)
            return self.model.run(outputs, inputs)

    photos = [tmp_path / f"{number}.jpg" for number in range(3)]
    for path, size in zip(photos, ((2400, 1600), (1601, 2399), (900, 700))):
        photo = Image.new("RGB", size, (90, 120, 90))
        for name, left in (("collins.jpg", 20), ("obama.jpg", size[0] // 2 + 20)):
            with Image.open(SAMPLES / name) as face:
                photo.paste(face.resize((size[0] // 2 - 40,) * 2), (left, 30))
        photo.save(path)
    before = [engine.find(path) for path in photos]
    engine.finder, engine.large_finder = Card("small", engine.finder), Card("large", engine.finder)
    after = [engine.find(path) for path in photos]
    assert seen == {"small": {(1, 3, 640, 640)}, "large": {(1, 3, 1600, 1600)}}
    for ours, theirs in zip(after, before):
        assert len(ours) == len(theirs) == 2
        for one, other in zip(ours, theirs):
            assert one.look @ other.look > .999 and (one.x, one.y, one.turn) == pytest.approx((other.x, other.y, other.turn), abs=.002)


def test_the_owner_sees_what_is_being_worked_on(site):
    site.finder.look()
    seen = []
    find = site.finder.engine.find
    site.finder.engine.find = lambda path: seen.append(site.owner.get("/api/library").json()["finder"]) or find(path)
    make_photo(site.source / "1990/new.jpg", 250)
    site.app.state.library.scan()
    before = site.owner.get("/api/library").json()
    assert before["finder"]["left"] == 1 and before["scan"]["file"] is None and before["scan"]["added"] == 1
    site.finder.look()
    assert seen[0]["running"] and seen[0]["file"] == "1990/01/19900101_000000_sc.jpg"
    assert site.owner.get("/api/library").json()["finder"]["left"] == 0
    assert site.owner.get("/api/library").json()["gpu_image"] is False
    assert site.owner.get("/app.js").headers["cache-control"] == "no-cache"
    assert not {"scan", "finder", "contents", "gpu_image"} & site.carol.get("/api/library").json().keys()


def regions(path):
    """The size and the boxes that a file has for other programs, with the keys as in the standard."""
    out = subprocess.run(["exiftool", "-json", "-struct", "-XMP-mwg-rs:RegionInfo", path], capture_output=True, text=True, check=True)
    found = json.loads(out.stdout)[0].get("RegionInfo")
    return found and (found["AppliedToDimensions"], found["RegionList"])


def named(path):
    return sorted(box["Name"] for box in (regions(path) or (0, []))[1] if "Name" in box)


def write_waiting(site):
    site.app.state.writer.look()
    with site.app.state.db.read() as con:
        assert not con.execute("SELECT 1 FROM photos WHERE unwritten").fetchone()


def test_taking_a_name_off_a_face(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    first, second = faces(site.owner, site.ids[2])
    file, gone = site.library / "Undated/2.jpg", lambda face: site.owner.post(f"/api/faces/{face['id']}/unname")
    assert first["name"] == "Mary" and site.carol.post(f"/api/faces/{first['id']}/unname").status_code == 403
    changes = gone(first).json()["changes"]
    write_waiting(site)
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == [None, None] and named(file) == []
    assert detail(site.owner, site.ids[2])["people"] == [] and detail(site.owner, site.ids[1])["people"] == ["Mary"]
    assert faces(site.owner, site.ids[2])[0]["guess"] is None and gone(first).json() == {"changes": []}
    site.finder._catch_up()  # it does not get the name back by itself, but it can be given again
    assert faces(site.owner, site.ids[2])[0]["name"] is None
    site.owner.post("/api/undo", json={"ids": changes})
    assert [f["name"] for f in faces(site.owner, site.ids[2])] == ["Mary", None] and named(file) == ["Mary"]

    site.owner.post(f"/api/faces/{second['id']}/name", json={"name": "Mary", "only": True})
    gone(first)  # another face there is still Mary
    write_waiting(site)
    assert detail(site.owner, site.ids[2])["people"] == ["Mary"] == named(file)
    assert name(site, first, "June").status_code == 200


def test_boxes_follow_the_names_of_faces(site):
    site.finder.look()
    two, one = site.library / "Undated/2.jpg", site.library / "Undated/1.jpg"
    first, second = faces(site.owner, site.ids[2])
    only = lambda face, who: site.owner.post(f"/api/faces/{face['id']}/name", json={"name": who, "only": True}).json()["changes"]
    undo = lambda changes: site.owner.post("/api/undo", json={"ids": changes})
    assert regions(two) is None
    tag(site.app.state, site.ids[2], "Mary")
    assert regions(two) is None  # it is not known which of the faces is Mary
    change = only(first, "Mary")  # who was tagged already
    write_waiting(site)
    size, [box] = regions(two)
    photo = detail(site.owner, site.ids[2])
    assert size == {"W": photo["width"], "H": photo["height"], "Unit": "pixel"}
    assert (box["Name"], box["Type"], box["Area"].pop("Unit")) == ("Mary", "Face", "normalized")
    middle = {"X": first["x"] + first["w"] / 2, "Y": first["y"] + first["h"] / 2, "W": first["w"], "H": first["h"]}
    assert box["Area"] == pytest.approx(middle, abs=1e-5)
    undo(change)
    assert regions(two) is None
    only(first, "Mary")
    only(second, "Bob")
    write_waiting(site)
    assert named(two) == ["Bob", "Mary"]
    swap = only(second, "Mary")
    write_waiting(site)
    assert named(two) == ["Mary", "Mary"]
    undo(swap)
    assert named(two) == ["Bob", "Mary"]

    people = {p["name"]: p["id"] for p in site.owner.get("/api/library").json()["people"]}
    site.owner.patch(f"/api/people/{people['Bob']}", json={"name": "Robert"})
    assert named(two) == ["Mary", "Robert"]
    gone = site.owner.post(f"/api/faces/{second['id']}/remove").json()["changes"]
    write_waiting(site)
    assert named(two) == ["Mary"]
    undo(gone)
    site.owner.post("/api/faces/show", json={"ids": [second["id"]]})
    write_waiting(site)
    assert named(two) == ["Mary", "Robert"]
    gone = site.owner.post("/api/photos/change", json={"ids": [site.ids[2]], "remove_person": "Mary"}).json()["changes"]
    assert named(two) == ["Robert"]
    undo(gone)
    assert named(two) == ["Mary", "Robert"] and named(one) == []


def test_files_of_faces_named_before_get_their_boxes(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    file = site.library / "Undated/1.jpg"
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-XMP-mwg-rs:RegionInfo=", file], check=True)
    changed = detail(site.owner, site.ids[1])["modified_at"]
    with sqlite3.connect(site.app.state.db.path) as con:
        con.execute("ALTER TABLE photos DROP COLUMN regions_found")
    type(site.app.state.db)(site.app.state.db.path)  # as when a new version starts
    assert site.owner.get("/api/library").json()["writer"]["left"] == 3
    write_waiting(site)
    assert named(file) == ["Mary"] and detail(site.owner, site.ids[1])["modified_at"] == changed


HAD = ("-XMP-mwg-rs:RegionInfo={AppliedToDimensions={W=60,H=40,Unit=pixel},RegionList=["
       "{Name=mary,Type=Face,Description=Waving,Area={X=0.9,Y=0.9,W=0.1,H=0.1,Unit=normalized}},"  # moved by us
       "{Name=Wrong,Type=Face,Area={X=0.21,Y=0.36,W=0.2,H=0.3,Unit=normalized}},"  # our Mary
       "{Name=Rex,Type=Pet,Area={X=0.2,Y=0.35,W=0.2,H=0.3,Unit=normalized}},"
       "{Name=A |{stranger|},Type=Face,Extensions={XMP-dc:Creator=[me]},Area={X=0.7,Y=0.5,W=0.1,H=0.1,Unit=normalized}}]}")


@pytest.mark.parametrize("ext", ["jpg", "png", "tif", "webp", "gif", "heic"])
def test_boxes_already_in_a_file_are_kept(tmp_path, ext):
    file = tmp_path / f"a.{ext}"
    make_photo(file, 1, [HAD])
    found = metadata.found_regions(metadata.read([file])[str(file)])
    before = regions(file)
    write = lambda faces, found: metadata.write(file, None, [], "", "sc", faces=faces, size=(60, 40), regions=found)
    write([{"name": "Mary", "x": .1, "y": .2, "w": .2, "h": .3}], found)
    size, boxes = regions(file)
    assert named(file) == ["A {stranger}", "Mary", "Rex"] and size == {"W": 60, "H": 40, "Unit": "pixel"}
    mary = next(box for box in boxes if box["Name"] == "Mary")
    assert mary["Description"] == "Waving" and mary["Area"]["X"] == pytest.approx(.2)
    assert next(box for box in boxes if "stranger" in box["Name"])["Extensions"] == {"XMP-dc:Creator": ["me"]}
    write([], found)
    assert regions(file) == before


def test_names_on_boxes_in_new_photos_are_tagged(site):
    make_photo(site.source / "had.jpg", 200, [HAD])
    site.app.state.library.scan()
    [photo] = [p["id"] for p in site.owner.get("/api/photos").json()["photos"] if p["name"] == "had.jpg"]
    assert detail(site.owner, photo)["people"] == ["A {stranger}", "mary", "Wrong"]
    site.owner.post("/api/photos/change", json={"ids": [photo], "remove_person": "Wrong"})
    assert named(site.library / "Undated/had.jpg") == ["A {stranger}", "Rex", "mary"]


@pytest.mark.parametrize("orientation", range(1, 9))
def test_boxes_are_right_in_turned_photos(tmp_path, orientation):
    """Other programs look for the box in the photo as it is stored, so that is where the face must be."""
    shown = Image.new("RGB", (300, 200))
    shown.paste((255, 255, 255), (30, 20, 90, 100))
    back = {2: 0, 3: 3, 4: 1, 5: 5, 6: 2, 7: 6, 8: 4}  # how Pillow takes back what each orientation does
    stored = shown.transpose(Image.Transpose(back[orientation])) if orientation > 1 else shown
    file = tmp_path / "turned.jpg"
    stored.save(file, quality=95)
    subprocess.run(["exiftool", "-q", "-n", "-overwrite_original", f"-Orientation={orientation}", file], check=True)
    with Image.open(file) as image:
        assert ImageOps.exif_transpose(image).getpixel((60, 60))[0] > 200  # the test itself turns it the right way
    metadata.write(file, None, ["Mary"], "", "sc", faces=[{"name": "Mary", "x": .1, "y": .1, "w": .2, "h": .4}], size=shown.size)
    size, [box] = regions(file)
    assert (size["W"], size["H"]) == stored.size
    x, y, w, h = (box["Area"][key] * side for key, side in zip("XYWH", stored.size * 2))
    found = np.asarray(stored.convert("L"))
    inside = found[round(y - h / 2):round(y + h / 2), round(x - w / 2):round(x + w / 2)]
    assert inside.min() == 255 and inside.size == (found == 255).sum()


def test_what_is_remembered_is_worked_out_again_after_a_change(tmp_path):
    db = Database(tmp_path / "photocollab.db")
    count = lambda con: db.remember(con, ("people",), lambda: asked.append(1) or con.execute("SELECT count(*) FROM people").fetchone()[0])
    asked = []
    for _ in range(2):
        with db.read() as con:
            assert count(con) == 0
    assert len(asked) == 1
    with db.write() as con:
        con.execute("INSERT INTO people (name) VALUES ('Mary')")
        assert count(con) == 1  # it is not final yet, so nobody else gets it
        with db.read() as other:
            assert count(other) == 0
    with db.read() as con:
        assert count(con) == 1
        con.execute("CREATE TEMP VIEW people AS SELECT * FROM main.people WHERE 0")  # as a user's own changes do
        assert count(con) == 0
    with db.read() as con:
        assert count(con) == 1
