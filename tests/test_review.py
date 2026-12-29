"""What users change shows for them at once, and waits for the owner. The rule itself is checked in test_history.py."""
import time

from tests.test_app import SUMMER, add_face, approve_albums, decide, detail, suggest, tag, tags
from tests.test_app import site as plain  # noqa: F401
from tests.test_faces import faces, site  # noqa: F401

LAKE = {"name": "Lake cabin", "lat": 40.0, "lon": -80.0}


def library(client):
    return client.get("/api/library").json()


def listed(client, view, value="", **more):
    return {p["id"] for p in client.get("/api/photos", params={"view": view, "value": value, **more}).json()["photos"]}


def waiting(client, photo, kind):
    return next(s for s in detail(client, photo)["suggestions"] if s["kind"] == kind and s["status"] == "pending")


def test_a_user_sees_their_own_changes_everywhere(plain):
    site, photo = plain, plain.first
    face = add_face(site.app.state, photo)
    before = detail(site.owner, photo), library(site.owner)["people"]
    for kind, value in (("date", SUMMER), ("location", LAKE), ("person", "Zoe"), ("description", "At the dock")):
        assert suggest(site.carol, photo, kind, value, face if kind == "person" else None).status_code == 200
    seen, shown = detail(site.carol, photo), library(site.carol)
    assert (seen["date_label"], seen["location"]["label"], seen["people"], seen["description"]) == ("Summer 1978", "Lake cabin", ["Zoe"], "At the dock")
    assert [y["year"] for y in shown["years"]] == [1978] and [p["name"] for p in shown["places"]] == ["Lake cabin"]
    [zoe] = shown["people"]
    assert zoe["name"] == "Zoe" and zoe["count"] == 1 and listed(site.carol, "person", zoe["id"]) == {photo}
    assert listed(site.carol, "year", 1978) == listed(site.carol, "place", "Lake cabin") == {photo}
    assert listed(site.carol, "undated") == listed(site.carol, "placeless") == {site.second} and shown["undated"] == 1
    for words in ("zoe", "dock", "summer", "cabin"):
        assert listed(site.carol, "all", q=words) == {photo}, words
    assert site.carol.get("/api/places", params={"q": "cabin"}).json()[0]["used"] == 1

    for other in (site.ray, site.owner):  # for the others nothing changed, but they see what waits
        now = detail(other, photo)
        assert not now["date"] and not now["location"] and not now["people"] and not now["description"]
        assert [s["status"] for s in now["suggestions"]] == ["pending"] * 4 and not library(other)["people"]
        assert listed(other, "undated") >= {photo} and listed(other, "all", q="zoe") == set()
    assert (detail(site.owner, photo) | {"suggestions": []}, library(site.owner)["people"]) == before

    assert site.owner.post(f"/api/photos/{photo}/approve", json={"ids": [s["id"] for s in seen["suggestions"]]}).status_code == 200
    for who in (site.carol, site.ray, site.owner):
        assert detail(who, photo)["people"] == ["Zoe"] and detail(who, photo)["date_label"] == "Summer 1978"
    assert detail(site.carol, photo)["answers"] == []


def test_the_user_is_told_what_the_owner_kept_instead(plain):
    site, photo = plain, plain.first
    suggest(site.carol, photo, "date", SUMMER)
    suggest(site.carol, photo, "person", "Zoe", add_face(site.app.state, photo))
    suggest(site.carol, photo, "location", LAKE)
    suggest(site.carol, photo, "description", "At the dock")
    decide(site.owner, waiting(site.owner, photo, "date"), value={"k": "year", "y": 1979})
    decide(site.owner, waiting(site.owner, photo, "person"), value="Zoey")
    decide(site.owner, waiting(site.owner, photo, "location"), approve=False)
    decide(site.owner, waiting(site.owner, photo, "description"), approve=False)
    seen = detail(site.carol, photo)
    assert (seen["date_label"], seen["people"], seen["location"], seen["description"]) == ("1979", ["Zoey"], None, "")
    assert {a["kind"]: (a["asked"], a["kept"]) for a in seen["answers"]} == {
        "date": ("Summer 1978", "1979"), "person": ("Zoe", "Zoey"), "location": ("Lake cabin", ""), "description": ("At the dock", "")}
    assert detail(site.ray, photo)["answers"] == [] and "answers" not in detail(site.owner, photo)

    suggest(site.carol, photo, "date", {"k": "year", "y": 1980})  # a new change takes the place of the note
    assert "date" not in {a["kind"] for a in detail(site.carol, photo)["answers"]} and detail(site.carol, photo)["date_label"] == "1980"
    with site.app.state.db.write() as con:
        con.execute("UPDATE suggestions SET answered_at = ? WHERE status != 'pending'", (time.time() - 40 * 24 * 3600,))
    assert detail(site.carol, photo)["answers"] == []


def test_changing_something_back_leaves_nothing_to_review(plain):
    site, photo = plain, plain.first
    assert suggest(site.carol, photo, "location", None).status_code == 400
    suggest(site.carol, photo, "location", LAKE)
    assert suggest(site.carol, photo, "location", None).status_code == 200  # there really was none
    assert not detail(site.carol, photo)["suggestions"] and library(site.owner)["review"] == 0
    suggest(site.carol, photo, "date", SUMMER)
    assert site.carol.delete(f"/api/suggestions/{waiting(site.carol, photo, 'date')['id']}").status_code == 200
    assert not detail(site.carol, photo)["date"]


def test_two_users_can_enter_the_same_name(plain):
    site, photo = plain, plain.first
    face = add_face(site.app.state, photo)
    assert suggest(site.ray, photo, "person", "Zoe", face).status_code == suggest(site.carol, photo, "person", "zoe", face).status_code == 200
    assert suggest(site.carol, photo, "person", "Zoe", face).status_code == 400
    assert detail(site.carol, photo)["people"] == ["zoe"] and detail(site.ray, photo)["people"] == ["Zoe"]
    decide(site.owner, waiting(site.owner, photo, "person"))
    assert [s["status"] for s in detail(site.owner, photo)["suggestions"]] == ["approved"] * 2
    assert detail(site.owner, photo)["people"] == ["Zoe"] and detail(site.carol, photo)["answers"] == []


def test_people_are_only_named_by_their_faces(plain):
    site, photo = plain, plain.first
    for add in (lambda: suggest(site.carol, photo, "person", "Zoe"),
                lambda: site.owner.post("/api/photos/change", json={"ids": [photo], "add_person": "Zoe"}),
                lambda: site.owner.post("/api/tasks/change", json={"ids": [photo], "add_person": "Zoe"})):
        assert 400 <= add().status_code < 500
    tag(site.app.state, photo, "Ann")  # a name from the file, without a face, stays and can be taken off
    assert detail(site.owner, photo)["people"] == ["Ann"] and not detail(site.owner, photo)["suggestions"]
    with site.app.state.db.write() as con:  # what a user said before 0.9.55 can still be approved
        con.execute("INSERT INTO suggestions (photo_id, user_id, kind, value, status, created_at, asked) VALUES (?, ?, 'person', '\"Zoe\"', 'pending', 1, '\"Zoe\"')",
                    (photo, site.users["Carol"]))
    decide(site.owner, waiting(site.owner, photo, "person"))
    assert detail(site.owner, photo)["people"] == ["Ann", "Zoe"]
    site.owner.post("/api/photos/change", json={"ids": [photo], "remove_person": "Ann"})
    assert detail(site.owner, photo)["people"] == ["Zoe"]


def test_a_face_that_a_user_names_is_named_for_them(site):
    site.finder.look()
    one, two = site.ids[1], site.ids[2]
    face = faces(site.carol, one)[0]["id"]
    say = lambda name, **more: site.carol.post(f"/api/photos/{one}/suggestions/person", json={"value": name, "face": face, **more})
    assert say("Ann").status_code == say("Mary", everywhere=True).status_code == 200  # the second name replaces the first
    assert [f["name"] for f in faces(site.carol, one)] == ["Mary"]
    assert faces(site.carol, two)[0]["name"] == "Mary" and detail(site.carol, two)["people"] == ["Mary"]
    [mary] = library(site.carol)["people"]
    assert mary["count"] == 2 and mary["face"]  # only in photos that are shared with Carol
    assert not library(site.owner)["people"] and [f["name"] for f in faces(site.owner, one)] == [None]
    assert site.carol.get("/api/faces").json()["total"] == 1 and site.owner.get("/api/faces").json()["total"] == 3

    site.owner.post(f"/api/faces/{face}/name", json={"name": "Eve", "only": True})  # what is final wins
    assert [f["name"] for f in faces(site.carol, one)] == ["Eve"]


def album_of(site, name="Best"):
    return site.carol.post("/api/albums", json={"name": name, "add": [site.first]}).json()["id"]


def test_the_owner_approves_part_of_the_changes_to_an_album(plain):
    site, names = plain, lambda who: [a["name"] for a in library(who)["albums"]]
    album = album_of(site)
    url = f"/api/albums/{album}"
    assert not site.owner.get("/api/review/albums").json()  # a new album is final
    site.owner.patch(url, json={"users": [site.users["Ray"]]})
    site.carol.patch(url, json={"name": "Finest", "details": "Ours", "add": [site.second], "remove": [site.first]})
    suggest(site.carol, site.first, "date", SUMMER)  # changes to a photo and an album show together
    assert detail(site.carol, site.first)["date_label"] == "Summer 1978"
    assert names(site.carol) == ["Finest", "Lake"] and listed(site.carol, "album", album) == {site.second}
    assert names(site.ray) == names(site.owner) == ["Best", "Lake"] and listed(site.ray, "album", album) == {site.first}
    [mine] = [a for a in library(site.carol)["albums"] if a["mine"]]
    assert mine["waiting"] == "the new name, the details, 1 photo added, 1 photo taken out" and mine["count"] == 1
    assert library(site.owner)["review"] == 2  # an album and a photo

    [review] = site.owner.get("/api/review/albums").json()
    assert (review["by"], review["name"], review["new_name"]["value"], review["add"][0]["photo"]) == ("Carol", "Best", "Finest", site.second)
    name, details, add, remove = (c["id"] for c in (review["new_name"], review["new_details"], *review["add"], *review["remove"]))
    site.carol.patch(url, json={"details": "Ours too"})  # meanwhile, so the owner has not seen it
    assert site.owner.post(url + "/decide", json={"approve": [name, details]}).status_code == 400
    assert site.carol.post(url + "/decide", json={"approve": [name]}).status_code == 403
    assert site.owner.post(url + "/decide", json={"approve": [name, add], "ignore": [remove], "name": "Very best"}).status_code == 200
    assert names(site.carol) == names(site.ray) == ["Lake", "Very best"]
    assert listed(site.carol, "album", album) == listed(site.ray, "album", album) == {site.first, site.second}
    assert site.carol.get(url).json()["details"] == "Ours too" and site.ray.get(url).json()["details"] == ""
    approve_albums(site)
    assert site.ray.get(url).json()["details"] == "Ours too" and library(site.owner)["review"] == 1


def test_deleting_an_album_waits_and_can_be_taken_back(plain):
    site, album = plain, album_of(plain)
    url, there = f"/api/albums/{album}", lambda who: "Best" in [a["name"] for a in library(who)["albums"]]
    assert site.carol.delete(url).status_code == 200 and not there(site.carol) and there(site.owner)
    assert site.carol.get(url).status_code == 404 and listed(site.carol, "album", album) == set()
    assert site.carol.delete(url + "/changes").status_code == 200 and there(site.carol)
    site.carol.delete(url)
    [review] = site.owner.get("/api/review/albums").json()
    site.owner.post(url + "/decide", json={"ignore": [review["delete"]["id"]]})
    [mine] = [a for a in library(site.carol)["albums"] if a["mine"]]
    assert mine["answer"] == "The owner kept this album as it was."
    site.carol.delete(url)
    approve_albums(site)
    assert not there(site.owner) and not there(site.carol)


def test_changing_an_album_back_leaves_nothing_to_review(plain):
    site, album = plain, album_of(plain)
    for change in ({"add": [site.second]}, {"remove": [site.second]}, {"name": "Other"}, {"name": "Best"}, {"remove": [site.first]}, {"add": [site.first]}):
        assert site.carol.patch(f"/api/albums/{album}", json=change).status_code == 200
    assert not site.owner.get("/api/review/albums").json()


def test_an_approved_name_that_another_album_has_is_refused(plain):
    site, album = plain, album_of(plain)
    site.carol.patch(f"/api/albums/{album}", json={"name": "New"})
    site.carol.post("/api/albums", json={"name": "New"})
    [review] = site.owner.get("/api/review/albums").json()
    ids = {"approve": [review["new_name"]["id"]]}
    assert site.owner.post(f"/api/albums/{album}/decide", json=ids).status_code == 400
    assert site.owner.post(f"/api/albums/{album}/decide", json={**ids, "name": "Newer"}).status_code == 200


def test_an_album_never_shows_its_maker_a_photo_that_is_not_shared(plain):
    site, album, hidden = plain, album_of(plain), plain.ids["again.jpg"]
    site.carol.patch(f"/api/albums/{album}", json={"add": [hidden, site.second]})
    assert listed(site.carol, "album", album) == {site.first, site.second}
    assert site.carol.get(f"/api/photos/{hidden}").status_code == 404
    [review] = site.owner.get("/api/review/albums").json()
    assert [change["photo"] for change in review["add"]] == [site.second]


def test_nothing_is_written_before_it_is_approved(plain):
    site = plain
    before = {p: p.read_bytes() for p in site.library.rglob("*") if p.is_file()}
    for kind, value in (("date", SUMMER), ("location", LAKE), ("person", "Zoe"), ("description", "At the dock")):
        suggest(site.carol, site.first, kind, value, add_face(site.app.state, site.first) if kind == "person" else None)
    site.app.state.writer.look()
    assert before == {p: p.read_bytes() for p in site.library.rglob("*") if p.is_file()}
    decide(site.owner, waiting(site.owner, site.first, "person"))
    assert tags(site.library / "Undated/scan_0147.jpg")["XMP-iptcExt:PersonInImage"] == "Zoe"
