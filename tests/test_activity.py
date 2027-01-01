"""Who visits, for how long, and what they look at, which only the owner sees."""
import pytest

from photocollab import activity
from tests.test_app import SUMMER, comment, site, suggest  # noqa: F401


@pytest.fixture
def clock(monkeypatch):
    """The time as `activity` sees it, which a test can move on."""
    now = [activity.time.time()]
    monkeypatch.setattr(activity, "time", type("Clock", (), {"time": staticmethod(lambda: now[0])}))
    return now


def here(client, photo=None):
    assert client.post("/api/here", json={"photo": photo}).status_code == 200


def seen(site, **params):
    result = site.owner.get("/api/activity", params=params).json()
    return result, {one["username"]: one for one in result["people"]}


def test_visits_and_time(site, clock):
    start = clock[0]
    here(site.carol)
    for step in (30, 30, 10):
        clock[0] += step
        here(site.carol)
    clock[0] += 600  # a while without anyone there is still the same visit, but not time spent
    here(site.carol)
    clock[0] += 30
    here(site.carol)
    carol = seen(site)[1]["Carol"]
    assert (carol["visits"], round(carol["seconds"]), carol["here"], carol["sign_ins"]) == (1, 100, True, 1)
    clock[0] += activity.BREAK + 1
    assert not seen(site)[1]["Carol"]["here"]
    here(site.carol)
    result, people = seen(site)
    assert people["Carol"]["visits"] == 2 and round(people["Carol"]["longest"]) == 100 and people["Ray"]["visits"] == 0
    assert sum(visits for _, _, visits in result["times"]) == 2 and [one["photos"] for one in result["recent"]] == [0, 0]
    assert seen(site, since=start + 60)[1]["Carol"]["visits"] == 1


def test_photos_looked_at(site, clock):
    for photo in (site.first, site.second, site.first, None):  # again in the same visit does not count
        here(site.carol, photo)
    here(site.ray, site.first)
    here(site.ray, site.ids["again.jpg"])  # is not shared with them
    here(site.owner, site.second)
    result, people = seen(site)
    assert [(one["id"], one["times"], one["people"]) for one in result["looked"]] == [(site.first, 2, 2), (site.second, 1, 1)]
    assert "Owner" not in people and (people["Carol"]["photos"], people["Ray"]["photos"]) == (2, 1)
    result, people = seen(site, me=True)
    assert people["Owner"]["photos"] == 1 and {one["id"]: one["times"] for one in result["looked"]} == {site.first: 2, site.second: 2}
    assert [one["times"] for one in seen(site, user=site.users["Ray"])[0]["looked"]] == [1]
    site.owner.post("/api/photos/delete", json={"ids": [site.first]})
    assert [one["id"] for one in seen(site)[0]["looked"]] == [site.second]


def test_comments_and_changes(site):
    comment(site.carol, site.first, "At the lake")
    comment(site.owner, site.first, "Which one?")
    suggest(site.carol, site.first, "date", SUMMER)
    suggest(site.carol, site.first, "description", "The lake")
    site.owner.post("/api/photos/change", json={"ids": [site.second], "description": "x"})
    result, people = seen(site)
    assert (people["Carol"]["comments"], people["Carol"]["changes"]) == (1, 2) and result["about"] == {"dates": 1, "descriptions": 1}
    assert [(one["id"], one["times"]) for one in result["talked"]] == [(site.first, 1)]
    assert [(one["id"], one["times"]) for one in result["changed"]] == [(site.first, 2)]
    result, people = seen(site, me=True)
    assert result["about"]["photos"] == 1 and {one["id"] for one in result["changed"]} == {site.first, site.second}


def test_only_the_owner_sees_it_and_it_leaves_no_trace_elsewhere(site):
    assert site.carol.get("/api/activity").status_code == 403 and site.client(None).post("/api/here", json={}).status_code == 401
    state, count = site.app.state.db, "SELECT (SELECT count(*) FROM actions), (SELECT count(*) FROM history)"
    with state.read() as con:
        before = tuple(con.execute(count).fetchone())
    version = state.version
    here(site.carol, site.first)
    with state.read() as con:
        assert tuple(con.execute(count).fetchone()) == before and state.version == version
    site.owner.delete(f"/api/users/{site.users['Carol']}")
    with state.read() as con:
        assert con.execute("SELECT (SELECT count(*) FROM visits) + (SELECT count(*) FROM looks)").fetchone()[0] == 0
    assert list(seen(site)[1]) == ["Ray"]
