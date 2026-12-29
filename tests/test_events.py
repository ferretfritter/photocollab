from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageEnhance

from photocollab import events, models
from photocollab.config import Config
from photocollab.contents import Engine
from photocollab.events import box
from photocollab.main import create_app
from tests.test_app import HEADERS, make_photo, tag
from tests.test_contents import MODELS, SAMPLES

PARTY, BEACH, SNOW = range(3)


class PretendEngine:
    """Each photo shows the scene that a test put in its color: tens are the scene, ones make it a little different."""

    processor = {"gpu": None, "why": None}

    def picture(self, path):
        with Image.open(path) as image:
            shade = round(image.convert("RGB").getpixel((5, 5))[0] / 4)
        look = np.zeros(64, np.float32)
        look[shade // 10], look[10 + shade] = .95, .15
        return look / np.linalg.norm(look)


PHOTOS = {  # name: scene and number
    "1965/19650704-120000_p_sc_aaa_d1-2.png": (PARTY, 0), "1965/19650704-120100_p_sc_aaa_d2-2.png": (PARTY, 1),
    "loose/one_p_sc_bbb_d1-1.png": (PARTY, 2), "1980/19800704-120000_p_sc_ccc_d1-1.png": (PARTY, 3),
    "1965/19650801-120000_p_sc_aaa_d1-2.png": (BEACH, 0), "1965/19650801-120100_p_sc_aaa_d1-2.png": (BEACH, 1),
    "snow/a.png": (SNOW, 0), "snow/b.png": (SNOW, 1)}


@pytest.fixture
def site(tmp_path):
    for name, (scene, number) in PHOTOS.items():
        make_photo(tmp_path / "photos" / name, (scene * 10 + number) * 4)
    app = create_app(Config(source=tmp_path / "photos", data=tmp_path / "data", scan_minutes=0))
    app.state.library.scan()
    app.state.contents.engine = PretendEngine()
    app.state.contents.look()
    app.state.events.look()
    owner, carol = TestClient(app, headers=HEADERS), TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    with app.state.db.read() as con:
        ids = {PHOTOS[row["original"]]: row["id"] for row in con.execute("SELECT id, original FROM photos")}
    return SimpleNamespace(app=app, owner=owner, carol=carol, ids=ids, events=app.state.events, source=tmp_path / "photos")


def similar(client, photo, **options):
    return client.get("/api/photos", params={"view": "similar", "value": photo, **options}).json()["photos"]


def test_boxes():
    assert box("1940s/1949/19491203-120100_p_sc_15alqpp3xg_d5-5.jpg") == "Box 15alqpp3xg"
    assert box("1960/06/19600600-JUN1960S10.jpg") == "Folder 1960 / 06"
    assert box("loose.jpg") == "Not in a folder"


def test_an_event_is_found_across_boxes_but_not_with_photos_from_other_years(site):
    found = site.owner.get("/api/events").json()
    party = sorted(site.ids[PARTY, n] for n in range(3))
    assert [event["ids"] for event in found] == [party]  # the beach and the snow are each in one box
    assert found[0]["boxes"] == 2 and found[0]["undated"] == 1 and found[0]["dates"] == ["July 4, 1965"]
    assert site.owner.get("/api/library").json()["events"] == 1
    shown = site.owner.get("/api/photos", params={"view": "event", "value": ",".join(map(str, party))}).json()["photos"]
    assert [photo["box"] for photo in shown] == ["Box aaa", "Box aaa", "Box bbb"]
    assert shown[0]["date"] == {"k": "day", "y": 1965, "m": 7, "d": 4} and shown[2]["date"] is None


def test_an_answered_event_is_not_asked_about_until_another_photo_is_found(site):
    ids = site.owner.get("/api/events").json()[0]["ids"]
    site.owner.post("/api/events/done", json={"ids": ids})
    assert site.owner.get("/api/events").json() == [] and site.owner.get("/api/library").json()["events"] == 0
    site.owner.post("/api/events/again", json={"ids": ids})
    assert len(site.owner.get("/api/events").json()) == 1
    site.owner.post("/api/events/done", json={"ids": ids})
    make_photo(site.source / "new/x_sc_ddd_d1-1.png", 4 * 4)
    site.app.state.library.scan()
    site.app.state.contents.look()
    site.events.look()
    [event] = site.owner.get("/api/events").json()
    assert set(ids) < set(event["ids"])


def test_a_deleted_photo_leaves_its_event_at_once(site):
    site.owner.post("/api/photos/delete", json={"ids": [site.ids[PARTY, 2]]})
    assert site.owner.get("/api/events").json() == []
    site.events.look()
    assert site.owner.get("/api/events").json() == []


def test_photos_that_are_in_one_event_already_are_not_asked_about(site):
    [group] = site.owner.get("/api/events").json()
    made = site.owner.post("/api/timeline", json={"name": "Party", "add": group["ids"]}).json()["id"]
    assert site.owner.get("/api/events").json() == []
    site.owner.delete(f"/api/timeline/{made}")
    assert len(site.owner.get("/api/events").json()) == 1


def test_a_date_that_does_not_fit_ends_an_event(site):
    site.owner.post("/api/photos/change", json={"ids": [site.ids[PARTY, 2]], "date": {"k": "year", "y": 1980}})
    site.events.look()
    [event] = site.owner.get("/api/events").json()
    assert event["ids"] == sorted([site.ids[PARTY, 2], site.ids[PARTY, 3]])


def test_photos_like_one_photo(site):
    me = site.ids[PARTY, 0]
    from_other_boxes = similar(site.owner, me)
    assert [p["id"] for p in from_other_boxes] == [me, site.ids[PARTY, 2]]
    assert from_other_boxes[1]["likely"]
    assert {p["id"] for p in similar(site.owner, f"{me}-all")} == {site.ids[PARTY, n] for n in range(4)}
    assert site.owner.get("/api/photos", params={"view": "similar", "value": "999"}).status_code == 404


def test_relatives_only_get_photos_shared_with_them(site):
    shared = [site.ids[PARTY, 0], site.ids[PARTY, 2]]
    album = site.owner.post("/api/albums", json={"name": "Party"}).json()["id"]
    user = site.owner.post("/api/users", json={"username": "Carol", "password": "long enough"}).json()["id"]
    site.owner.patch(f"/api/albums/{album}", json={"add": shared, "users": [user]})
    site.carol.post("/api/login", json={"username": "Carol", "password": "long enough"})
    found = similar(site.carol, shared[0])
    assert [p["id"] for p in found] == shared
    assert not {"box", "date", "original"} & found[0].keys()  # the folders are only for the owner
    assert site.carol.get("/api/photos", params={"view": "similar", "value": site.ids[PARTY, 1]}).status_code == 404
    assert site.carol.get("/api/photos", params={"view": "event", "value": "1,2"}).status_code == 404
    assert site.carol.get("/api/events").status_code == 403


def test_the_same_people_make_photos_more_alike(site):
    a, b = site.ids[PARTY, 0], site.ids[PARTY, 2]
    before = site.events.similar(a, [b], True)[0][b]
    tag(site.app.state, a, "Mary")
    tag(site.app.state, b, "Mary")
    assert before < site.events.similar(a, [b], True)[0][b] <= before + events.MOST_PEOPLE


def test_the_limit_follows_how_alike_photos_from_other_years_are():
    starts = np.linspace(-1.001, 1.001, 2003)[:-1]

    def limit(same, different):
        counts = [np.histogram(values, np.append(starts, 1.001))[0] for values in (same, different)]
        return events._limit(starts, *counts)

    alike, chance = np.full(200, .95), np.linspace(-.4, .4, 10000)
    assert limit([], []) == events.USUAL
    assert limit(np.append(alike, chance), chance) == events.LOWEST  # nothing is alike by chance
    assert limit(np.append(alike, np.linspace(-.4, .72, 10000)), np.linspace(-.4, .72, 10000)) == .75


@pytest.mark.skipif(not (MODELS / models.PICTURES).exists(), reason="the models are not downloaded")
def test_the_real_model_knows_a_scene_again(tmp_path):
    engine, looks = Engine(MODELS), []
    for name in ("collins", "obama"):  # each photo twice, as if taken from another side and faded
        with Image.open(SAMPLES / f"{name}.jpg") as photo:
            width, height = photo.size
            photo.crop((0, 0, width * 4 // 5, height)).save(tmp_path / "left.png")
            ImageEnhance.Color(photo.crop((width // 5, 0, width, height))).enhance(.3).save(tmp_path / "right.png")
        looks += [engine.picture(tmp_path / "left.png"), engine.picture(tmp_path / "right.png")]
    looks = np.array(looks) - np.mean(looks, 0)
    looks /= np.linalg.norm(looks, axis=1, keepdims=True)
    alike = looks @ looks.T
    assert min(alike[0, 1], alike[2, 3]) > .5 > alike[:2, 2:].max()
