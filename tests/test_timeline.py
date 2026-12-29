"""Events that people put together. That what users do waits for the owner is also checked in test_history.py."""
from photocollab import timeline
from tests.test_app import detail, site, suggest  # noqa: F401
from tests.test_review import library, listed

YEAR = {"k": "year", "y": 1978}


def events(client):
    return client.get("/api/timeline").json()["events"]


def answers(client):
    return client.get("/api/timeline").json()["answers"]


def make(client, name, photos, **more):
    response = client.post("/api/timeline", json={"name": name, "add": photos, **more})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def change(client, event, **more):
    response = client.patch(f"/api/timeline/{event}", json=more)
    assert response.status_code == 200, response.text
    return response.json()["added"]


def decide(site, approve=True, **more):
    [waits] = site.owner.get("/api/review/events").json()
    return site.owner.post(f"/api/timeline/changes/{waits['id']}/decide", json={"approve": approve, **more})


def test_an_event_changes_no_photo(site):
    files = {p: p.read_bytes() for p in site.library.rglob("*") if p.is_file()}
    before = detail(site.owner, site.first)
    event = make(site.owner, " Lake ", [site.first, site.second], date=YEAR, details="With everyone")
    assert detail(site.owner, site.first) == before | {"events": [{"id": event, "name": "Lake", "date": YEAR, "date_label": "1978"}]}
    assert files == {p: p.read_bytes() for p in site.library.rglob("*") if p.is_file()}
    assert listed(site.owner, "moment", event) == {site.first, site.second} == listed(site.owner, "all", q="lake")
    third = site.ids["19811225_091500_sc.jpg"]
    assert change(site.owner, event, add=[site.first, third], remove=[site.second]) == [third]
    assert listed(site.owner, "moment", event) == {site.first, third}
    assert site.owner.delete(f"/api/timeline/{event}").status_code == 200
    assert not events(site.owner) and detail(site.owner, site.first) == before


def test_the_timeline_goes_by_the_event_or_else_its_photos(site):
    third = site.ids["19811225_091500_sc.jpg"]
    make(site.owner, "Unknown", [site.first])
    make(site.owner, "Christmas", [third, site.second])
    entered = make(site.owner, "Summer", [third], date=YEAR)
    assert [(e["name"], e["label"], e["year"], e["count"], e["undated"]) for e in events(site.owner)] == [
        ("Summer", "1978", 1978, 1, 0), ("Christmas", "December 25, 1981", 1981, 2, 1), ("Unknown", "", None, 1, 1)]
    change(site.owner, entered, date=None)
    assert events(site.owner)[0]["label"] == "December 25, 1981"
    site.owner.post("/api/photos/change", json={"ids": [site.second], "date": YEAR})
    assert events(site.owner)[0]["name"] == "Christmas" and events(site.owner)[0]["label"] == "1978 to 1981"
    site.owner.post("/api/photos/change", json={"ids": [site.second], "date": {"k": "month", "y": 1981, "m": 12}})
    assert events(site.owner)[0]["label"] == "December 1981"
    assert library(site.owner)["timeline"] == 3
    site.owner.post("/api/photos/delete", json={"ids": [site.second]})
    assert {e["name"]: e["count"] for e in events(site.owner)}["Christmas"] == 1


def test_what_cannot_be_an_event(site):
    for body in ({"name": " ", "add": [site.first]}, {"name": "x", "add": []}, {"name": "x", "add": [999]}, {"name": "x", "add": [site.first], "date": {"k": "year", "y": 1}}):
        assert 400 <= site.owner.post("/api/timeline", json=body).status_code < 500
    assert not events(site.owner) and site.owner.patch("/api/timeline/5", json={"name": "x"}).status_code == 404


def test_a_new_event_of_a_user_waits(site):
    third = site.ids["19811225_091500_sc.jpg"]  # not shared with Carol
    event = make(site.carol, "Lake", [site.first, third], date=YEAR)
    assert event >= timeline.NEW and listed(site.carol, "moment", event) == {site.first}
    [own] = events(site.carol)
    assert (own["name"], own["label"], own["count"], own["mine"], own["waiting"]) == ("Lake", "1978", 1, True, "this new event")
    assert detail(site.carol, site.first)["events"][0]["name"] == "Lake" and library(site.carol)["timeline"] == 1
    for other in (site.ray, site.owner):
        assert not events(other) and not detail(other, site.first)["events"] and library(other)["timeline"] == 0
        assert listed(other, "moment", event) == set() and other.patch(f"/api/timeline/{event}", json={"name": "x"}).status_code == 404
    assert library(site.owner)["review"] == 1 and not detail(site.owner, site.first)["date"]
    assert change(site.carol, event, name="At the lake", add=[site.second]) == [site.second]
    assert decide(site, name="Lake day", skip=[site.second]).status_code == 200
    [final] = events(site.owner)
    assert (final["name"], final["count"], final["by"], final["mine"]) == ("Lake day", 1, "Carol", False)
    assert [e["name"] for e in events(site.ray)] == ["Lake day"] and events(site.carol)[0]["waiting"] == ""
    assert "not exactly" in answers(site.carol)[0] and not answers(site.ray)
    assert listed(site.carol, "moment", event) == {site.first}  # her page still has the old number
    assert change(site.carol, event, details="Fun") == [] and events(site.carol)[0]["waiting"] == "the details"


def test_an_ignored_event_is_gone(site):
    make(site.carol, "Lake", [site.first])
    decide(site, approve=False)
    assert not events(site.carol) and not events(site.owner) and answers(site.carol) == ["The owner did not take over your event Lake."]


def test_two_users_change_the_same_event(site):
    event = make(site.owner, "Lake", [site.first])
    change(site.carol, event, name="Pond", add=[site.second])
    assert change(site.ray, event, remove=[site.first]) == []
    assert listed(site.carol, "moment", event) == {site.first, site.second} and listed(site.ray, "moment", event) == set()
    assert listed(site.owner, "moment", event) == {site.first} and library(site.owner)["review"] == 2
    change(site.carol, event, name="Lake", remove=[site.second])  # as it was, so nothing waits
    assert len(site.owner.get("/api/review/events").json()) == 1 and not events(site.carol)[0]["waiting"]
    decide(site)
    assert listed(site.owner, "moment", event) == set() and not events(site.carol)
    assert site.carol.delete(f"/api/timeline/{event}").status_code == 404


def test_users_delete_only_their_own_events(site):
    event = make(site.owner, "Lake", [site.first])
    assert site.carol.delete(f"/api/timeline/{event}").status_code == 403
    make(site.carol, "Mine", [site.first])
    decide(site)
    mine = next(e["id"] for e in events(site.carol) if e["mine"])
    site.carol.delete(f"/api/timeline/{mine}")
    assert [e["name"] for e in events(site.carol)] == ["Lake"] and len(events(site.owner)) == 2
    site.carol.delete(f"/api/timeline/{mine}/changes")
    assert len(events(site.carol)) == 2
    site.carol.delete(f"/api/timeline/{mine}")
    decide(site)
    assert len(events(site.owner)) == 1


def test_users_see_only_events_with_photos_they_may_see(site):
    third = site.ids["19811225_091500_sc.jpg"]
    make(site.owner, "Christmas", [third])
    both = make(site.owner, "Winter", [site.first, third])
    assert [(e["name"], e["count"], e["label"]) for e in events(site.carol)] == [("Winter", 1, "")]  # nor the date of the other photo
    assert listed(site.carol, "moment", both) == {site.first}
    site.owner.patch(f"/api/users/{site.users['Carol']}", json={"can_suggest": False})
    assert site.carol.post("/api/timeline", json={"name": "x", "add": [site.first]}).status_code == 403
    assert site.carol.patch(f"/api/timeline/{both}", json={"name": "x"}).status_code == 403
