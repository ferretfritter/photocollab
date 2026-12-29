"""Work on many photos, which goes on without the page that asked for it."""
import time

from fastapi.testclient import TestClient

from photocollab import metadata
from photocollab.tasks import Item

from .test_app import detail, site, tag, tags  # noqa: F401

LAKE = {"name": "Lake", "lat": 1, "lon": 2}


def give(site, kind, **body):
    response = site.owner.post(f"/api/tasks/{kind}", json=body)
    assert response.status_code == 200, response.text
    return response.json()["task"]


def shown(site):
    return site.owner.get("/api/library").json()["tasks"]


def tend(site, task, action):
    return site.owner.post(f"/api/tasks/{task}/{action}")


def test_a_task_goes_on_by_itself(site):
    """Nobody asks for anything after giving the task."""
    with TestClient(site.app):  # this starts the background work
        ids = list(site.ids.values())
        give(site, "change", ids=ids, location=LAKE)
        until = time.monotonic() + 20
        with site.app.state.db.read() as con:
            while con.execute("SELECT count(*) FROM photos WHERE location_label = 'Lake'").fetchone()[0] < len(ids):
                assert time.monotonic() < until
                time.sleep(.05)


def test_progress_stop_and_undo(site):
    tasks, ids = site.app.state.tasks, list(site.ids.values())
    task = give(site, "change", ids=ids, location=LAKE)
    (now,) = shown(site)
    assert (now["doing"], now["said"], now["done"], now["total"], now["can_stop"], now["can_undo"]) == (
        "Setting the place of 5 photos", None, 0, 5, True, False)
    assert now["file"] and tend(site, task, "undo").status_code == 400
    tasks._next()
    tasks._next()
    assert shown(site)[0]["done"] == 2
    tend(site, task, "stop")
    tasks.look()
    (now,) = shown(site)
    assert now["said"] == "Stopped. Set the place of 2 photos." and now["can_undo"] and not now["can_stop"]
    placed = lambda: [i for i in ids if detail(site.owner, i)["location"]]
    assert placed() == ids[:2]

    tend(site, task, "undo")
    tasks.look()
    assert not placed() and [one["said"] for one in shown(site)] == ["Undone in 2 photos."]
    assert tend(site, task, "undo").status_code == 400
    tend(site, shown(site)[0]["id"], "close")
    assert shown(site) == []
    assert site.carol.post(f"/api/tasks/{task}/undo").status_code == 403 and "tasks" not in site.carol.get("/api/library").json()


def test_one_bad_photo_does_not_stop_the_others(site, monkeypatch):
    write = metadata.write

    def fail(path, **contents):
        if str(site.first) == path.name.split(".")[1]:
            raise metadata.MetadataError("damaged")
        write(path, **contents)

    monkeypatch.setattr(metadata, "write", fail)
    with site.app.state.db.write() as con:  # a task from before 0.9.55, when names were also given without a face
        task = site.app.state.tasks.add(con, "change", {"add": "Mary"}, [Item(site.first), Item(site.second)])
    site.app.state.tasks.look()
    (now,) = shown(site)
    assert now["said"] == "Tagged Mary in 1 photo." and now["failed"] == 1 and now["problems"][0]["file"] == "scan_0147.jpg"
    assert detail(site.owner, site.first)["people"] == [] and detail(site.owner, site.second)["people"] == ["Mary"]
    monkeypatch.setattr(metadata, "write", write)
    tend(site, task, "retry")
    site.app.state.tasks.look()
    (now,) = shown(site)
    assert now["said"] == "Tagged Mary in 2 photos." and not now["failed"]
    tend(site, task, "undo")
    site.app.state.tasks.look()
    assert [detail(site.owner, i)["people"] for i in (site.first, site.second)] == [[], []]


def test_undo_leaves_photos_that_were_changed_since(site):
    task = give(site, "change", ids=[site.first, site.second], location=LAKE)
    site.app.state.tasks.look()
    site.owner.post("/api/photos/change", json={"ids": [site.first], "description": "Later"})
    tend(site, task, "undo")
    site.app.state.tasks.look()
    (now,) = shown(site)
    assert now["failed"] == 1 and "changed again since" in now["problems"][0]["why"]
    assert detail(site.owner, site.first)["location"] and not detail(site.owner, site.second)["location"]


def test_photos_deleted_meanwhile_are_left_alone(site):
    give(site, "change", ids=[site.first, site.second], date={"k": "year", "y": 1970})
    site.owner.post("/api/photos/delete", json={"ids": [site.first]})
    site.app.state.tasks.look()
    assert shown(site)[0]["said"] == "Dated 1 photo."
    site.owner.post("/api/photos/restore", json={"ids": [site.first]})
    assert not detail(site.owner, site.first)["date"]


def test_photos_restored_meanwhile_are_not_erased(site):
    ids = [site.first, site.second]
    site.owner.post("/api/photos/delete", json={"ids": ids})
    give(site, "erase", ids=ids)
    site.owner.post("/api/photos/restore", json={"ids": [site.first]})
    site.app.state.tasks.look()
    assert shown(site)[0]["said"] == "Deleted 1 photo for good."
    assert site.owner.get(f"/api/photos/{site.first}").status_code == 200 and site.owner.get(f"/api/photos/{site.second}").status_code == 404


def test_removing_places_says_when_there_were_none(site):
    give(site, "change", ids=[site.first], clear_location=True)
    site.app.state.tasks.look()
    assert shown(site)[0]["said"] == "None of these photos has a place."


def test_editing_a_place_takes_all_its_photos_and_waits_for_the_last_edit(site):
    ids = [site.first, site.second]
    give(site, "change", ids=ids, location=LAKE)
    site.app.state.tasks.look()
    give(site, "change", place="Lake", place_name="Cabin")
    site.app.state.tasks._next()
    for place in ("Lake", "Cabin"):  # some photos have each name now, and they are close together
        assert site.owner.post("/api/tasks/change", json={"place": place, "place_name": "Pond"}).status_code == 400
    site.app.state.tasks.look()
    assert shown(site)[-1]["said"] == "Saved the place of 2 photos."
    assert {detail(site.owner, i)["location"]["label"] for i in ids} == {"Cabin"}
    assert site.owner.post("/api/tasks/change", json={"place": "Gone", "place_name": "x"}).status_code == 404


def test_renaming_goes_first_and_takes_photos_found_meanwhile(site):
    ids = list(site.ids.values())
    for photo in ids[:3]:
        tag(site.app.state, photo, "Jun")
    give(site, "change", ids=ids, location=LAKE)
    person = site.owner.get("/api/library").json()["people"][0]["id"]
    new = site.owner.patch(f"/api/people/{person}", json={"name": "June"}).json()
    assert new["task"] and detail(site.owner, ids[0])["people"] == ["June"]
    assert site.owner.patch(f"/api/people/{person}", json={"name": "Ann"}).status_code == 400  # not both at once
    site.app.state.tasks._next()
    assert detail(site.owner, ids[1])["people"] == ["June"] and not detail(site.owner, ids[0])["location"]
    tag(site.app.state, ids[4], "Jun")
    site.app.state.tasks.look()
    assert [detail(site.owner, i)["people"] for i in ids] == [["June"]] * 3 + [[], ["June"]]
    assert [(p["id"], p["name"]) for p in site.owner.get("/api/library").json()["people"]] == [(new["id"], "June")]


def test_a_new_day_for_many_photos_keeps_their_times(site):
    ids = [site.ids["19811225_091500_sc.jpg"], site.first, site.second]
    day = {"k": "day", "y": 1980, "m": 12, "d": 24}
    names = lambda: [detail(site.owner, i)["name"] for i in ids]
    before = names()
    task = give(site, "change", ids=ids, date=day, keep_time=True)
    site.app.state.tasks.look()
    assert names() == ["19801224_091500_sc.jpg", "19801224_000000_sc.jpg", "19801224_000001_sc.jpg"]
    assert tags(site.library / "1980/12/19801224_091500_sc.jpg")["ExifIFD:DateTimeOriginal"] == "1980:12:24 09:15:00"
    tend(site, task, "undo")
    site.app.state.tasks.look()
    assert names() == before

    give(site, "change", ids=ids, date={**day, "t": "18:00"}, keep_time=True)  # a time that was entered is for all
    site.app.state.tasks.look()
    assert names() == ["19801224_180000_sc.jpg", "19801224_180001_sc.jpg", "19801224_180002_sc.jpg"]
    give(site, "change", ids=ids[:1], date={"k": "month", "y": 1980, "m": 12}, keep_time=True)
    site.app.state.tasks.look()
    assert detail(site.owner, ids[0])["date"] == {"k": "month", "y": 1980, "m": 12}
