"""Work on many photos, which goes on without the page that asked for it."""
import time

import pytest
from fastapi.testclient import TestClient

from photocollab import metadata
from photocollab.tasks import Item

from .test_app import SUMMER, add_face, detail, set_family, site, tag, tags  # noqa: F401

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


def test_the_time_left_of_tasks(site):
    tasks, ids = site.app.state.tasks, list(site.ids.values())
    first, second = give(site, "change", ids=ids, location=LAKE), give(site, "change", ids=ids, date=SUMMER)
    seconds = lambda: {one["id"]: one["seconds"] for one in shown(site)}
    assert seconds() == {first: None, second: None}
    tasks.paces["change"].took.extend([2] * 5)
    assert seconds() == {first: 10, second: 20}  # the second one waits for the first
    tasks._next()
    tasks.paces["change"].took.extend([2] * 200)
    assert seconds() == {first: 8, second: 18}
    tasks.look()
    assert seconds() == {first: None, second: None}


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


def test_editing_a_place_takes_all_its_photos_and_is_done_after_the_last_edit(site):
    ids = [site.first, site.second]
    give(site, "change", ids=ids, location=LAKE)
    site.app.state.tasks.look()
    give(site, "change", place="Lake", place_name="Cabin")
    site.app.state.tasks._next()
    for place, name in (("Lake", "Pond"), ("Cabin", "Pool")):  # some photos have each name now
        give(site, "change", place=place, place_name=name)
    site.app.state.tasks.look()
    assert [one["said"] for one in shown(site)[-2:]] == ["Saved the place of 2 photos."] * 2
    assert {detail(site.owner, i)["location"]["label"] for i in ids} == {"Pool"}
    assert site.owner.post("/api/tasks/change", json={"place": "Gone", "place_name": "x"}).status_code == 404


def test_editing_a_place_that_photos_are_still_moving_to(site):
    a, b, c = list(site.ids.values())[:3]
    far, home = {"name": "Far", "lat": 40, "lon": 50}, {"name": "Home", "lat": -30, "lon": 9}
    give(site, "change", ids=[a, b], location=LAKE)
    site.app.state.tasks.look()
    give(site, "change", place="Lake", location=far)
    site.app.state.tasks._next()  # one is there, and the other is still at the lake
    give(site, "change", ids=[b], location=home)
    give(site, "change", ids=[c], location=far)
    give(site, "change", place="Far", place_name="Farm")
    site.app.state.tasks.look()
    assert [detail(site.owner, i)["location"]["name"] for i in (a, b, c)] == ["Farm", "Home", "Farm"]


def named(site):
    return {p["name"]: p["count"] for p in site.owner.get("/api/library").json()["people"]}


def rename(site, person, name):
    response = site.owner.patch(f"/api/people/{person}", json={"name": name})
    assert response.status_code == 200, response.text
    return response.json()


def people(site):
    return {p["name"]: p["id"] for p in site.owner.get("/api/library").json()["people"]}


def finish(site):
    """Do everything that waits, and check that the files say the same as the pages."""
    site.app.state.tasks.look()
    site.app.state.writer.look()
    assert all(one["said"] and not one["failed"] for one in shown(site))
    with site.app.state.db.read() as con:
        paths = {row["id"]: row["path"] for row in con.execute("SELECT id, path FROM photos")}
    for photo in site.ids.values():
        written = tags(site.library / paths[photo]).get("XMP-iptcExt:PersonInImage", [])
        assert sorted([written] if isinstance(written, str) else written) == detail(site.owner, photo)["people"]
    return named(site)


def crowd(site, **where):
    ids = list(site.ids.values())
    for name, photos in where.items():
        for photo in photos:
            tag(site.app.state, ids[photo], name)
    return people(site)


def test_new_names_for_several_people_at_once(site):
    who = crowd(site, Jun=[0, 1, 2], Bob=[2, 3, 4], Ann=[0, 1])
    assert rename(site, who["Jun"], "June")["task"] and rename(site, who["Bob"], "Rob")["task"]
    assert site.owner.post(f"/api/people/{who['Ann']}/combine", json={"keep": people(site)["June"]}).status_code == 200
    assert len(shown(site)) == 3 and not any(one["said"] for one in shown(site))  # nothing had to be finished first
    assert finish(site) == {"June": 3, "Rob": 3}


@pytest.mark.parametrize("last", ["Jan", "Jun", "June", "june", "Bob"])
@pytest.mark.parametrize("page", ["old", "new"])
@pytest.mark.parametrize("done", [0, 1])
def test_another_new_name_before_the_last_one_is_saved(site, last, page, done):
    """Also from a page that still shows the person by the old name."""
    who = crowd(site, Jun=[0, 1, 2, 3], Bob=[3, 4])
    new = rename(site, who["Jun"], "June")
    for _ in range(done):
        site.app.state.tasks._next()
    result = rename(site, who["Jun"] if page == "old" else new["id"], last)
    assert finish(site) == ({"Bob": 5} if last == "Bob" else {last: 4, "Bob": 2})
    assert people(site)[last] == result["id"]


def test_someone_else_gets_a_name_that_is_being_replaced(site):
    who = crowd(site, Jun=[0, 1, 2], Bob=[2, 3, 4])
    rename(site, who["Jun"], "June")
    rename(site, who["Bob"], "Jun")
    assert finish(site) == {"June": 3, "Jun": 3}


def test_combining_with_someone_whose_new_name_is_still_being_saved(site):
    who = crowd(site, Jun=[0, 1, 2], Bob=[2, 3, 4])
    new = rename(site, who["Jun"], "June")["id"]
    combine = lambda gone, keep: site.owner.post(f"/api/people/{gone}/combine", json={"keep": keep}).json()
    assert combine(new, who["Jun"]) == {"id": new, "task": None}
    assert combine(who["Bob"], who["Jun"])["id"] == new
    assert finish(site) == {"June": 5}


def test_what_is_saved_about_someone_whose_new_name_is_still_being_saved(site):
    who = crowd(site, Jun=[0, 1, 2], Bob=[3], Ann=[4])
    assert set_family(site.owner, who["Jun"], Bob="child").status_code == 200
    new = rename(site, who["Jun"], "June")["id"]
    born = {"k": "year", "y": 1950}
    assert site.owner.put(f"/api/people/{who['Jun']}", json={"born": born, "family": [{"name": "Ann", "kind": "parent"}]}).status_code == 200
    finish(site)
    (june,) = (p for p in site.owner.get("/api/library").json()["people"] if p["id"] == new)
    assert june["born"] == born and {one["name"]: one["kind"] for one in june["family"]} == {"Bob": "child", "Ann": "parent"}


def test_a_new_name_while_faces_are_still_being_named(site):
    """The faces that wait get the new name, and none gets it next to another face of the same person."""
    state, ids = site.app.state, list(site.ids.values())
    faces = [add_face(state, photo) for photo in [*ids, ids[4]]]
    with state.db.write() as con:
        con.execute("UPDATE faces SET group_id = 1")
    task = site.owner.post(f"/api/faces/{faces[0]}/name", json={"name": "Jun"}).json()["task"]
    state.tasks._next()
    rename(site, people(site)["Jun"], "June")
    assert finish(site) == {"June": 5}
    assert [one["said"] for one in shown(site)] == ["Named June in 5 photos.", "Renamed Jun to June in 2 photos."]
    with state.db.read() as con:
        assert con.execute("SELECT count(*) FROM faces WHERE person_id IS NOT NULL").fetchone()[0] == 5
    tend(site, task, "undo")
    state.tasks.look()
    assert named(site) == {}


def test_who_renamed_someone_is_known_when_it_is_finished_early(site):
    who = crowd(site, Jun=[0, 1, 2])
    rename(site, who["Jun"], "June")
    rename(site, who["Jun"], "Jan")
    finish(site)
    with site.app.state.db.read() as con:
        rows = con.execute("SELECT action_id, count(*) AS n FROM history WHERE item = 'photo_people' AND change = 'added'"
                           " AND action_id IN (SELECT id FROM actions WHERE kind = 'rename_person') GROUP BY action_id").fetchall()
    assert [row["n"] for row in rows] == [3, 3]


def test_renaming_goes_first_and_takes_photos_found_meanwhile(site):
    ids = list(site.ids.values())
    for photo in ids[:3]:
        tag(site.app.state, photo, "Jun")
    give(site, "change", ids=ids, location=LAKE)
    person = site.owner.get("/api/library").json()["people"][0]["id"]
    new = site.owner.patch(f"/api/people/{person}", json={"name": "June"}).json()
    assert new["task"] and detail(site.owner, ids[0])["people"] == ["June"]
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
