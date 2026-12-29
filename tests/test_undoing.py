"""Undoing something from the history, also when much has happened since."""
import json

import numpy as np
import pytest

from photocollab import claude, undoing
from tests.test_app import detail
from tests.test_app import tags as all_tags
from tests.test_faces import JUN, faces, name, site  # noqa: F401
from tests.test_history import do, everything, last, rows, steps

LAKE = {"name": "Lake", "lat": 1, "lon": 2}


def history(client, **params):
    return client.get("/api/history", params=params).json()


def undo(site, action, who=None, status=200):
    response = (who or site.owner).post(f"/api/history/{action}/undo")
    assert response.status_code == status, response.text
    site.app.state.tasks.look()
    site.app.state.writer.look()
    return response.json()


def change(site, photo, **new):
    site.owner.post("/api/photos/change", json={"ids": photo if isinstance(photo, list) else [photo], **new}).raise_for_status()
    return last(site, "actions")


def path(site, photo):
    return site.library / rows(site, "SELECT path FROM photos WHERE id = ?", photo)[0]["path"]


def tags(file):
    return {key.split(":")[-1]: value for key, value in all_tags(file).items()}


def without(kept, *skipped):
    """What the history keeps, without the numbers of the groups of faces, which are only for the app."""
    kept = {table: lines for table, lines in kept.items() if table not in skipped}
    return kept


def test_each_thing_can_be_undone_and_done_again(site, monkeypatch):
    """After everything that people can do, undoing it brings back all that was there, and undoing that does it again."""
    site.finder.look()
    site.finder.engine.drawn = list(JUN)
    site.app.state.claude.key = "key"

    def no_answer(*_):
        raise claude.Failed("No answer.")

    monkeypatch.setattr(site.app.state.claude, "ask", no_answer)
    tried, before, ahead = set(), None, None
    going = steps(site)
    ahead = next(going)
    while ahead:
        (kind, client, step), before = ahead, everything(site)
        step()
        after, action = everything(site), last(site, "actions")
        mine = undoing.OWNER if client is site.owner else undoing.USER if client is site.carol else set()
        ahead = next(going, None)
        # Undoing something with the button at the bottom needs it to be as it was just done.
        if kind not in mine or before == after or ahead and ahead[0] in ("undo", "tend_task", "undo_action"):
            continue
        tried.add(kind)
        shown = next(one for one in history(client)["actions"] if one["id"] == action)
        assert shown["can_undo"] and shown["mine"], kind
        assert undo(site, action, client)["stays"] == 0, kind
        now = everything(site)
        if kind in ("import_tree", "decide_import") and client is site.owner:  # the import stays in the list as undone
            now, before = without(now, "tree_imports", "person_changes"), without(before, "tree_imports", "person_changes")
        if kind == "add_face":  # an empty row stays, so that its number is not used again
            assert not any(one["id"] == last(site, "faces") for one in faces(site.owner, site.ids[3]))
        else:
            assert now == before, kind
        assert next(one for one in history(client)["actions"] if one["id"] == action)["undone"], kind
        if client is site.owner:
            undo(site, last(site, "actions"))
            if kind != "add_face":
                assert without(everything(site), "tree_imports") == without(after, "tree_imports"), kind
            assert not next(one for one in history(client)["actions"] if one["id"] == action)["undone"], kind
        else:
            step()  # so that the steps that follow have it
    assert tried >= (undoing.OWNER | undoing.USER) - {"undo_action", "change_many"}  # there is a test for many photos below


def test_only_what_was_not_changed_since_is_undone(site):
    one, two = site.ids[1], site.ids[2]
    first = change(site, [one, two], description="At the lake", date={"k": "year", "y": 1970})
    change(site, one, date={"k": "year", "y": 1980})
    third = change(site, one, source="box")
    assert undo(site, first)["stays"] == 1
    assert detail(site.owner, one)["date"]["y"] == 1980 and not detail(site.owner, one)["description"]
    assert not detail(site.owner, two)["date"] and detail(site.owner, one)["source"] == "box"
    undo(site, first, status=400)  # it was undone already
    assert undo(site, third)["stays"] == 0  # a later one can still be undone after that, and brings nothing else back
    assert detail(site.owner, one)["date"]["y"] == 1980 and not detail(site.owner, one)["description"]


def test_the_file_is_changed_back_too(site):
    one = site.ids[1]
    before = path(site, one)
    action = change(site, one, description="At the lake", date={"k": "year", "y": 1970}, location=LAKE)
    dated = path(site, one)
    assert tags(dated)["Description"] == "At the lake"
    undo(site, action)
    now = detail(site.owner, one)
    assert (path(site, one), now["description"], now["location"]) == (before, "", None) and not dated.exists()
    written = tags(before)
    assert not written.get("Description") and "GPSLatitude" not in written


def test_nothing_is_undone_if_all_of_it_was_changed_since(site):
    first = change(site, site.ids[1], description="One")
    change(site, site.ids[1], description="Two")
    do(site, site.owner, "post", "tasks/change", {"ids": [site.ids[1]], "location": LAKE})  # which has nothing to do with it
    assert "“Changed photos”. Undo that first" in undo(site, first, status=400)["detail"]
    assert detail(site.owner, site.ids[1])["description"] == "Two" and not history(site.owner)["actions"][2]["undone"]


def test_combining_people_can_be_undone(site):
    site.finder.look()
    mary, jun = faces(site.owner, site.ids[1])[0], faces(site.owner, site.ids[2])[1]
    name(site, mary, "Mary")
    name(site, jun, "Jun")
    number = lambda who: rows(site, "SELECT id FROM people WHERE name = ?", who)[0]["id"]
    do(site, site.owner, "put", f"people/{number('Jun')}", {"description": "My uncle", "born": {"k": "year", "y": 1930}})
    do(site, site.owner, "put", f"people/{number('Jun')}/family", {"family": [{"name": "Ada", "kind": "child"}]})
    before = everything(site)
    do(site, site.owner, "post", f"people/{number('Jun')}/combine", {"keep": number("Mary")})
    action = last(site, "actions")
    assert not rows(site, "SELECT * FROM people WHERE name = 'Jun'")
    # What is done to someone else meanwhile stays.
    change(site, site.ids[2], description="Later")
    assert undo(site, action)["stays"] == 0
    after = everything(site)
    assert {t: v for t, v in after.items() if t != "photos"} == {t: v for t, v in before.items() if t != "photos"}
    assert detail(site.owner, site.ids[2])["people"] == ["Jun", "Mary"] and detail(site.owner, site.ids[2])["description"] == "Later"
    assert sorted(tags(path(site, site.ids[2]))["PersonInImage"]) == ["Jun", "Mary"]


def test_a_name_can_be_taken_back_after_the_person_got_another_name(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    action = last(site, "actions")
    do(site, site.owner, "patch", f"people/{rows(site, 'SELECT id FROM people')[0]['id']}", {"name": "Maria"})
    # In one photo, somebody said since that it is someone else. That stays.
    do(site, site.owner, "post", f"faces/{faces(site.owner, site.ids[3])[0]['id']}/name", {"name": "Eve", "only": True})
    assert undo(site, action)["stays"] == 1
    assert [detail(site.owner, site.ids[i])["people"] for i in (1, 2, 3)] == [[], [], ["Eve"]]


def test_the_app_does_not_name_a_face_again_after_undoing_that(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    action = last(site, "actions")
    site.looks[6] = [site.looks[1][0]]
    with site.app.state.db.write() as con:
        con.execute("DELETE FROM face_scans WHERE photo_id = ?", (site.ids[6],))
    site.finder.look()
    assert detail(site.owner, site.ids[6])["people"] == ["Mary"]
    undo(site, action)
    site.finder.look()
    assert [detail(site.owner, site.ids[i])["people"] for i in (1, 2, 3, 6)] == [[], [], [], ["Mary"]]


def test_a_deleted_album_comes_back_with_everything_in_it(site):
    album = rows(site, "SELECT * FROM albums")[0]
    do(site, site.carol, "post", f"albums/{album['id']}/comments", {"text": "So nice"})
    do(site, site.owner, "delete", f"albums/{album['id']}")
    action = last(site, "actions")
    other = do(site, site.owner, "post", "albums", {"name": "Other"})["id"]
    assert other == album["id"]  # the number is used again
    undo(site, action)
    back = rows(site, "SELECT * FROM albums WHERE name = 'Lake'")[0]
    assert back["id"] != other and back["created_at"] == pytest.approx(album["created_at"], abs=1)
    assert site.carol.get("/api/photos", params={"view": "album", "value": back["id"]}).json()["total"] == 2
    assert [one["text"] for one in site.carol.get(f"/api/albums/{back['id']}").json()["comments"]] == ["So nice"]
    made = next(one for one in history(site.owner)["actions"] if one["what"] == "Made an album" and any("Other" in line for line in one["lines"]))
    do(site, site.owner, "patch", f"albums/{other}", {"add": [site.ids[3]]})
    undo(site, made["id"], status=400)  # it has something else in it by now


def test_users_only_see_and_take_back_their_own(site):
    one = site.ids[1]
    mine = change(site, one, description="From the owner")
    assert site.carol.post(f"/api/photos/{one}/suggestions/date", json={"value": {"k": "year", "y": 1970}}).status_code == 200
    asked = last(site, "actions")
    assert {row["id"] for row in history(site.carol)["actions"]} == {asked} and not history(site.carol)["users"]
    assert history(site.carol, by=1) == history(site.carol)
    undo(site, mine, site.carol, 400)
    seen = history(site.owner)["actions"][0]
    assert (seen["by"], seen["waits"], seen["can_undo"]) == ("Carol", True, False)
    undo(site, asked, status=400)  # the owner answers it instead
    undo(site, asked, site.carol)
    assert not rows(site, "SELECT * FROM suggestions")
    site.carol.post(f"/api/photos/{one}/suggestions/date", json={"value": {"k": "year", "y": 1971}})
    asked = last(site, "actions")
    site.owner.post(f"/api/suggestions/{last(site, 'suggestions')}/decide", json={"approve": True})
    answer = last(site, "actions")
    assert "answered" in undo(site, asked, site.carol, 400)["detail"]
    undo(site, answer)
    assert rows(site, "SELECT status FROM suggestions") == [{"status": "pending"}] and not detail(site.owner, one)["date"]
    undo(site, asked, site.carol)


def test_what_is_still_being_done_is_stopped_and_undone(site):
    ids = [site.ids[i] for i in range(1, 7)]
    site.owner.post("/api/tasks/change", json={"ids": ids, "location": LAKE})
    action = last(site, "actions")
    for _ in range(2):
        site.app.state.tasks._next()
    undo(site, action)
    assert not any(detail(site.owner, i)["location"] for i in ids)
    assert not [task for task in site.owner.get("/api/library").json()["tasks"] if task["doing"].startswith("Setting")]
    undo(site, last(site, "actions"))  # only what was done is done again
    assert sum(bool(detail(site.owner, i)["location"]) for i in ids) == 2


def test_the_list_says_what_was_done(site):
    site.finder.look()
    name(site, faces(site.owner, site.ids[1])[0], "Mary")
    change(site, site.ids[1], date={"k": "year", "y": 1970})
    site.owner.post("/api/chats", json={"users": [2], "text": "Just for you"})
    dated, named = history(site.owner)["actions"][:2]
    assert (dated["what"], dated["lines"], dated["photos"], dated["by"]) == ("Changed photos", ["Date: no date → 1970"], [site.ids[1]], "Owner")
    assert named["lines"] == ["Named Mary (3 times)", "Added Mary"] and named["count"] == 3
    undo(site, dated["id"])
    assert history(site.owner)["actions"][0]["what"] == "Undid “Changed photos”"
    assert "Just for you" not in json.dumps(history(site.owner))
    for i in range(40):
        change(site, site.ids[1], description=f"Number {i}")
    first = history(site.owner)
    assert first["more"] and len(first["actions"]) == undoing.PAGE
    rest = history(site.owner, before=first["actions"][-1]["id"])["actions"]
    assert rest[0]["id"] < first["actions"][-1]["id"] and rest[0]["lines"] == ["Description: “Number 8” → “Number 9”"]
    assert np.all(np.diff([one["id"] for one in first["actions"] + rest]) < 0)
