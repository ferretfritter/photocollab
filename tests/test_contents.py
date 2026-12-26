from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photocollab import models
from photocollab.config import Config
from photocollab.contents import ALIKE, Engine
from photocollab.main import create_app
from tests.test_app import HEADERS, make_photo

MODELS = Path(__file__).parent.parent / "models"
SAMPLES = Path(__file__).parent / "faces"


def vector(**parts):
    look = np.zeros(4, np.float32)
    for thing, fit in parts.items():
        look[["pool", "snow", "dog"].index(thing)] = fit
    look[3] = (1 - (look ** 2).sum()) ** .5
    return look


class PretendEngine:
    """Knows what a test put in each photo by its color. Words are found on their own axis."""

    processor = {"gpu": None, "why": None}
    shows = {1: vector(pool=.2), 2: vector(pool=.22), 3: vector(snow=.3), 4: vector(pool=ALIKE - .01, dog=.1), 6: vector(pool=.5)}

    def picture(self, path):
        with Image.open(path) as image:
            shade = round(image.convert("RGB").getpixel((5, 5))[0] / 20)
        if shade == 5:
            raise OSError("broken")
        return self.shows[shade]

    def text(self, words):
        return np.eye(4, dtype=np.float32)[["pool", "snow", "dog"].index(words) if words in ("pool", "snow", "dog") else 3] * (1 if words in ("pool", "snow", "dog") else 0)


@pytest.fixture
def site(tmp_path):
    for shade in range(1, 6):
        make_photo(tmp_path / f"photos/{shade}.jpg", shade * 20)
    app = create_app(Config(source=tmp_path / "photos", data=tmp_path / "data", scan_minutes=0))
    app.state.library.scan()
    app.state.contents.engine = PretendEngine()
    owner, carol = TestClient(app, headers=HEADERS), TestClient(app, headers=HEADERS)
    owner.post("/api/setup", json={"username": "Owner", "password": "long enough"})
    ids = {int(p["name"].split(".")[0]): p["id"] for p in owner.get("/api/photos").json()["photos"]}
    album = owner.post("/api/albums", json={"name": "Lake"}).json()["id"]
    user = owner.post("/api/users", json={"username": "Carol", "password": "long enough"}).json()["id"]
    owner.patch(f"/api/albums/{album}", json={"add": [ids[1], ids[3]], "users": [user]})
    carol.post("/api/login", json={"username": "Carol", "password": "long enough"})
    return SimpleNamespace(app=app, contents=app.state.contents, owner=owner, carol=carol, ids=ids)


def search(client, q, **options):
    result = client.get("/api/photos", params={"q": q, "sort": "match", **options}).json()
    return [int(p["name"].split(".")[0]) for p in result["photos"]], result["guessed"]


def test_photos_are_found_by_what_they_show(site):
    assert search(site.owner, "pool") == ([], 0)
    before = site.owner.get(f"/api/photos/{site.ids[1]}").json()["modified_at"]
    site.contents.look()
    assert search(site.owner, " Pool ") == ([2, 1], 2)  # the best match first
    assert search(site.owner, "pool", limit=1, offset=1) == ([1], 2)
    assert search(site.owner, "pool", sort="name") == ([1, 2], 2)
    assert search(site.owner, "dog") == ([4], 1)
    assert search(site.owner, "cat") == ([], 0)
    assert site.owner.get(f"/api/photos/{site.ids[1]}").json()["modified_at"] == before
    assert site.contents.status["done"] == 5


def test_relatives_find_only_photos_shared_with_them(site):
    site.contents.look()
    assert search(site.carol, "pool") == ([1], 1)
    assert search(site.carol, "snow") == ([3], 1)


def test_much_worse_matches_are_left_out_but_not_because_of_photos_a_relative_cannot_see(site):
    make_photo(site.app.state.library.config.source / "6.jpg", 120)
    site.app.state.library.scan()
    site.contents.look()
    assert search(site.owner, "pool") == ([6], 1)
    assert search(site.carol, "pool") == ([1], 1)


def test_photos_with_the_words_come_first(site):
    site.contents.look()
    site.owner.post("/api/photos/change", json={"ids": [site.ids[4]], "description": "By the pool"})
    assert search(site.owner, "pool") == ([4, 2, 1], 2)


def test_a_name_or_a_date_is_not_looked_for_in_the_picture(site):
    site.contents.look()
    site.owner.post("/api/photos/change", json={"ids": [site.ids[3]], "add_person": "Dog Pool"})
    assert search(site.owner, "pool") == ([3], 0)
    assert search(site.owner, "pool 1978") == ([], 0)


def test_each_photo_is_looked_at_once_and_a_broken_one_is_not_tried_again(site):
    site.contents.look()
    site.contents.look()
    assert site.contents.status["done"] == 0
    make_photo(site.app.state.library.config.source / "new.jpg", 40, size=(300, 200))
    site.app.state.library.scan()
    site.contents.look()
    assert site.contents.status["done"] == 1
    assert len(site.owner.get("/api/photos", params={"q": "pool", "sort": "match"}).json()["photos"]) == 3


@pytest.mark.skipif(not (MODELS / models.PICTURES).exists(), reason="the models are not downloaded")
def test_the_real_model_tells_photos_apart():
    engine = Engine(MODELS)
    assert engine.text("pool").shape == (768,)
    assert engine.tokenizer.encode("a swimming pool", add_special_tokens=False).ids[:4] == [235250, 18829, 8719, 0]  # as in training
    collins, obama = engine.picture(SAMPLES / "collins.jpg"), engine.picture(SAMPLES / "obama.jpg")
    astronaut, president = engine.text("an astronaut in a space suit"), engine.text("a man in a suit and tie")
    assert collins @ astronaut > ALIKE > obama @ astronaut
    assert obama @ president > ALIKE
    pool = engine.text("Pool")
    assert max(collins @ pool, obama @ pool) < ALIKE
