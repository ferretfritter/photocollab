"""The family tree, and what users change about people."""
import random
import re
import time

import pytest

from photocollab import tree
from photocollab.relatives import BACK
from tests.test_app import BORN, TREE, detail, family, hide_family, person, set_details, set_family, tag, tags
from tests.test_app import site  # noqa: F401


def drawn(*pairs):
    """The tree for these (name, what the other is to them, other name)."""
    order = list(dict.fromkeys(name for one, _, other in pairs for name in (one, other)))
    links = [link for one, kind, other in pairs for link in ((one, kind, other), (other, BACK[kind], one))]
    return tree.layout(links, order)


def places(found, at=0):
    return {p["id"]: (p["x"], p["y"]) for p in found["trees"][at]["people"]}


def check(found):
    """No two cards overlap, and nothing sticks out."""
    for one in found["trees"]:
        cards = [(p["x"], p["y"]) for p in one["people"]]
        for i, (x, y) in enumerate(cards):
            assert 0 <= x <= one["width"] - tree.CARD_WIDTH and 0 <= y <= one["height"] - tree.CARD_HEIGHT
            assert not any(y == b and abs(x - a) < tree.CARD_WIDTH + 20 for a, b in cards[:i])
        for path in one["lines"]:
            for command, first, second in re.findall(r"([MHV])(-?\d+)(?: (-?\d+))?", path):
                x, y = (first, second) if command == "M" else (first, 0) if command == "H" else (0, first)
                assert 0 <= int(x) <= one["width"] and 0 <= int(y) <= one["height"], path


def test_generations_are_rows_and_partners_are_beside_each_other():
    found = drawn(("Ann", "child", "Bea"), ("Ann", "partner", "Al"), ("Al", "child", "Bea"), ("Ann", "child", "Bob"), ("Al", "child", "Bob"),
                  ("Bob", "partner", "Eve"), ("Bob", "child", "Cy"), ("Eve", "child", "Cy"), ("Eve", "parent", "Dee"))
    check(found)
    at = places(found)
    rows = [{name for name, (_, y) in at.items() if y == level} for level in sorted({y for _, y in at.values()})]
    assert rows == [{"Ann", "Al", "Dee"}, {"Bea", "Bob", "Eve"}, {"Cy"}]
    for one, other in (("Ann", "Al"), ("Bob", "Eve")):
        assert abs(at[one][0] - at[other][0]) == tree.STEP
    assert len(found["trees"]) == 1 and not found["also"] and not found["trees"][0]["dashed"]
    assert len(found["trees"][0]["lines"]) == 5  # two couples, and three families


def test_what_follows_from_other_lines_is_not_said_again():
    lines = (("Gus", "child", "Pam"), ("Gus", "child", "Una"), ("Pam", "child", "Kit"), ("Una", "partner", "Ulf"), ("Una", "child", "Cal"))
    found = drawn(*lines, ("Kit", "grandparent", "Gus"), ("Kit", "aunt", "Una"), ("Kit", "aunt", "Ulf"), ("Pam", "sibling", "Una"), ("Kit", "cousin", "Cal"))
    assert not found["also"] and not found["trees"][0]["dashed"]
    found = drawn(*lines, ("Kit", "cousin", "Zoe"), ("Kit", "friend", "Pat"), ("Kit", "friend", "Cal"))
    check(found)
    assert found["also"] == [{"one": "Kit", "kind": "cousin", "other": "Zoe"}, {"one": "Cal", "kind": "friend", "other": "Kit"}, {"one": "Kit", "kind": "friend", "other": "Pat"}]
    assert len(found["trees"][0]["dashed"]) == 1 and found["friends"] == ["Pat"]
    at = places(found)
    assert at["Zoe"][1] == at["Kit"][1] and "Pat" not in at


def test_what_cannot_be_true_is_listed_instead():
    found = drawn(("Ann", "child", "Bea"), ("Bea", "child", "Cy"), ("Cy", "child", "Ann"))
    check(found)
    assert len(found["also"]) == 1 and len(places(found)) == 3


def test_separate_families_are_separate_and_the_largest_is_first():
    found = drawn(("X", "sibling", "Y"), ("Ann", "child", "Bea"), ("Bea", "child", "Cy"))
    assert [len(one["people"]) for one in found["trees"]] == [3, 2]
    assert tree.layout([], [])["trees"] == []


def test_any_family_can_be_drawn():
    for seed in range(60):
        chance = random.Random(seed)
        names = list(range(chance.randint(2, 40)))
        pairs = [(*chance.sample(names, 1), chance.choice(list(BACK)), chance.choice(names)) for _ in range(chance.randint(1, 70))]
        pairs = list({frozenset((a, b)): (a, kind, b) for a, kind, b in pairs if a != b}.values())
        found = drawn(*pairs)
        check(found)
        assert {name for a, _, b in pairs for name in (a, b)} == {p["id"] for one in found["trees"] for p in one["people"]} | set(found["friends"])


def test_a_large_family_is_drawn_quickly():
    chance, pairs, row, number = random.Random(3), [], [(0, 1)], 2
    pairs.append((0, "partner", 1))
    while number < 400:
        below = []
        for couple in row:
            for _ in range(chance.randint(2, 4)):
                child, partner, number = number, number + 1, number + 2
                pairs += [(parent, "child", child) for parent in couple] + [(child, "partner", partner)]
                below.append((child, partner))
        row = below
    began = time.time()
    check(drawn(*pairs))
    assert time.time() - began < 10


# ---- the page ------------------------------------------------------------

def page(client):
    return client.get("/api/family-tree").json()


def add_face(site, photo, name, score):
    with site.app.state.db.write() as con:
        return con.execute("INSERT INTO faces (photo_id, group_id, person_id, x, y, w, h, score, look) VALUES"
                           " (?, 0, (SELECT id FROM people WHERE name = ?), .1, .1, .2, .2, ?, x'')", (photo, name, score)).lastrowid


def test_the_page_shows_the_newest_clear_face_that_the_user_may_see(site):
    hidden = site.ids["19811225_091500_sc.jpg"]
    for photo in (site.first, site.second, hidden):
        tag(site.app.state, photo, "Mary")
    for photo, year in ((site.first, 1970), (site.second, 1975)):
        site.owner.post("/api/photos/change", json={"ids": [photo], "date": {"k": "year", "y": year}})
    set_family(site.owner, person(site.owner, "Mary")["id"], Bob="child")
    face = lambda who: {p["name"]: p["face"] for p in page(who)["people"]}
    small = add_face(site, site.second, "Mary", 20)
    assert face(site.owner) == {"Mary": small, "Bob": None}
    old = add_face(site, site.first, "Mary", 150)
    assert face(site.owner)["Mary"] == old  # the newer one is not clear
    newest = add_face(site, hidden, "Mary", 120)
    assert face(site.owner)["Mary"] == newest and face(site.carol)["Mary"] == old
    shown = {p["name"]: p for p in page(site.carol)["people"]}
    assert shown["Mary"]["count"] == 2 and shown["Bob"]["count"] == 0 and shown["Bob"]["family"][0]["kind"] == "parent"
    site.owner.post("/api/photos/delete", json={"ids": [hidden]})
    assert face(site.owner)["Mary"] == old


def test_family_details_can_be_kept_from_a_user(site):
    tag(site.app.state, site.first, "Mary")
    mary = person(site.owner, "Mary")["id"]
    site.owner.put(f"/api/people/{mary}/born", json={"born": BORN})
    site.owner.post("/api/photos/change", json={"ids": [site.first], "date": {"k": "year", "y": 1970}})
    assert person(site.carol, "Mary")["born"] == BORN and "Mary" in detail(site.carol, site.first)["ages"]
    assert site.carol.get("/api/library").json()["family"] == 0
    hide_family(site)
    assert "born" not in person(site.carol, "Mary") and "ages" not in detail(site.carol, site.first)
    assert site.carol.get("/api/family-tree").status_code == 403 and "family" not in site.carol.get("/api/library").json()
    assert site.carol.put(f"/api/people/{mary}/born", json={"born": None}).status_code == 403
    site.owner.patch(f"/api/users/{site.users['Ray']}", json={"can_suggest": False})  # who may only look
    assert person(site.ray, "Mary")["born"] == BORN
    assert site.ray.put(f"/api/people/{mary}/born", json={"born": None}).status_code == 403


def test_relatives_in_no_photo_can_be_named(site):
    tag(site.app.state, site.first, "Mary")
    tag(site.app.state, site.ids["19811225_091500_sc.jpg"], "Zoe")  # in a photo that Carol does not see
    set_family(site.owner, person(site.owner, "Mary")["id"], Bob="child")
    offered = lambda who: who.get("/api/library").json()["relatives"]
    assert offered(site.owner) == ["Bob"] and offered(site.carol) == ["Bob"]
    hide_family(site)
    assert offered(site.carol) == []
    bob = next(p["id"] for p in page(site.owner)["people"] if p["name"] == "Bob")
    face = add_face(site, site.first, None, 100)
    assert site.owner.post(f"/api/faces/{face}/name", json={"name": "Bob", "only": True}).status_code == 200
    assert person(site.owner, "Bob")["id"] == bob  # the one in the tree, and not a second one
    assert person(site.owner, "Bob")["family"][0]["name"] == "Mary" and offered(site.owner) == []


# ---- what users change ---------------------------------------------------

def reviews(site):
    return {(c["kind"], c["other"]): c for c in site.owner.get("/api/review/people").json()}


def answer(site, change, approve=True, value=None):
    return site.owner.post(f"/api/people/changes/{change['id']}/decide", json={"approve": approve, "value": value})


def test_a_user_changes_a_person_and_the_owner_decides(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    mary = person(site.owner, "Mary")["id"]
    set_family(site.owner, mary, Bob="child", Ann="aunt")
    before = person(site.owner, "Mary")
    assert set_family(site.carol, mary, Bob="sibling", Zoe="parent").status_code == 200  # and not Ann
    site.carol.put(f"/api/people/{mary}/born", json={"born": BORN})
    site.carol.put(f"/api/people/{mary}/details", json={"description": "Baker", "links": [TREE]})

    seen = person(site.carol, "Mary")
    assert {one["name"]: one["kind"] for one in seen["family"]} == {"Bob": "sibling", "Zoe": "parent"}
    assert (seen["born"], seen["description"], seen["links"]) == (BORN, "Baker", [TREE]) and len(seen["waiting"]) == 6
    assert {p["name"] for p in page(site.carol)["people"]} == {"Mary", "Bob", "Zoe"}
    for other in (site.owner, site.ray):  # the others see that it waits
        now = person(other, "Mary")
        assert len(now.pop("waiting")) == 6 and now.items() >= {k: v for k, v in before.items() if k not in ("waiting", "face")}.items()
        assert {p["name"] for p in page(other)["people"]} == {"Mary", "Bob", "Ann"}
    assert site.owner.get("/api/library").json()["review"] == 6
    zoe = next(p for p in page(site.carol)["people"] if p["name"] == "Zoe")["id"]
    assert site.carol.put(f"/api/people/{zoe}/died", json={"died": {"k": "year", "y": 1990}}).status_code == 200  # who only Carol has yet
    assert next(p for p in page(site.carol)["people"] if p["name"] == "Zoe")["life"] == "died 1990"

    waits = reviews(site)
    assert (waits["family", "Bob"]["value"], waits["family", "Bob"]["now"], waits["family", "Ann"]["value"]) == ("sibling", "child", None)
    assert site.carol.post(f"/api/people/changes/{waits['born', None]['id']}/decide", json={"approve": True}).status_code == 403
    assert answer(site, waits["died", None]).status_code == 400  # Zoe is not there yet
    assert answer(site, waits["family", "Zoe"], value="grandparent").status_code == 200
    assert answer(site, waits["died", None]).status_code == answer(site, waits["born", None]).status_code == 200
    assert answer(site, waits["family", "Ann"], approve=False).status_code == 200
    assert answer(site, waits["family", "Bob"]).status_code == answer(site, waits["links", None]).status_code == 200
    assert answer(site, waits["family", "Bob"]).status_code == 404
    site.app.state.writer.look()
    assert "Baker" not in str(tags(next(site.library.rglob("scan_0147.jpg"))))  # which still waits
    assert answer(site, waits["description", None], value="A baker").status_code == 200
    assert family(site, "Mary") == {"Zoe": "grandparent", "Ann": "aunt", "Bob": "sibling"} and not reviews(site)
    assert person(site.carol, "Mary")["description"] == person(site.ray, "Mary")["description"] == "A baker"
    assert {(a["kind"], a["other"]): (a["asked"], a["kept"]) for a in person(site.carol, "Mary")["answers"]} == {
        ("family", "Zoe"): ("parent", "grandparent"), ("family", "Ann"): (None, "aunt"), ("description", None): ("Baker", "A baker")}
    assert not person(site.ray, "Mary")["answers"]


def test_everything_about_a_person_is_saved_together(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    mary = person(site.owner, "Mary")["id"]
    put = lambda client, **new: client.put(f"/api/people/{mary}", json=new)
    known = lambda client: {key: person(client, "Mary")[key] for key in ("born", "died", "description", "links")}
    year = lambda y: {"k": "year", "y": y}
    assert put(site.owner, born=year(1900), died=year(1950), description="Baker", links=[TREE], family=[{"name": "Bob", "kind": "child"}]).status_code == 200
    assert put(site.owner, born=year(1960), died=year(1990)).status_code == 200  # each alone would not fit with what was there
    first = {"born": year(1960), "died": year(1990), "description": "Baker", "links": [TREE]}
    assert known(site.owner) == first and family(site, "Mary") == {"Bob": "child"}  # what was left out stays
    for bad in ({"died": year(1950)}, {"links": ["nothing"]}, {"family": [{"name": "Mary", "kind": "child"}]}):
        assert put(site.owner, **{"description": "x", "born": year(1961)} | bad).status_code == 400  # and then nothing is saved
    assert known(site.owner) == first
    assert put(site.owner, died=None).status_code == 200 and known(site.owner) == first | {"died": None}

    assert put(site.carol, born=year(1959), description="Baker", family=[]).status_code == 200
    assert set(reviews(site)) == {("born", None), ("family", "Bob")}  # only what is different
    assert known(site.carol)["born"] == year(1959) and known(site.owner)["born"] == year(1960)
    assert site.owner.put("/api/people/9999", json={"born": None}).status_code == 404


def test_changing_a_person_back_leaves_nothing_to_review(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    mary, bob = (person(site.owner, name)["id"] for name in ("Mary", "Bob"))
    set_family(site.owner, mary, Bob="child")
    set_family(site.carol, mary, Bob="sibling")
    set_family(site.carol, bob, Mary="parent")  # from the other side
    assert not reviews(site) and {one["kind"] for one in person(site.carol, "Mary")["family"]} == {"child"}
    site.carol.put(f"/api/people/{mary}/born", json={"born": BORN})
    [change] = reviews(site).values()
    assert site.ray.delete(f"/api/people/changes/{change['id']}").status_code == 404
    assert site.carol.delete(f"/api/people/changes/{change['id']}").status_code == 200 and not person(site.carol, "Mary")["born"]


def test_one_answer_settles_what_two_users_say_about_the_same(site):
    tag(site.app.state, site.first, "Mary", "Bob")
    mary, bob = (person(site.owner, name)["id"] for name in ("Mary", "Bob"))
    set_family(site.carol, mary, Bob="child")
    set_family(site.ray, bob, Mary="sibling")
    site.owner.patch(f"/api/people/{mary}", json={"name": "Maria"})  # what waits goes along
    mine = next(c for c in site.owner.get("/api/review/people").json() if c["by"] == "Carol")
    assert mine["person"] == "Maria" and answer(site, mine).status_code == 200
    assert not reviews(site) and family(site, "Maria") == {"Bob": "child"}
    [told] = person(site.ray, "Maria")["answers"]
    assert (told["asked"], told["kept"]) == ("sibling", "parent") and not person(site.carol, "Maria")["answers"]


@pytest.mark.parametrize("kind, value", [("born", "x"), ("born", {"k": "year", "y": 3000}), ("family", "boss"), ("family", {}), ("links", "x"), ("links", ["x"]), ("description", ["x"])])
def test_the_owner_cannot_approve_nonsense(site, kind, value):
    tag(site.app.state, site.first, "Mary")
    mary = person(site.owner, "Mary")["id"]
    site.carol.put(f"/api/people/{mary}/born", json={"born": BORN})
    site.carol.put(f"/api/people/{mary}/details", json={"description": "Baker", "links": [TREE]})
    set_family(site.carol, mary, Bob="child")
    change = next(c for (k, _), c in reviews(site).items() if k == kind)
    assert answer(site, change, value=value).status_code == 400 and len(reviews(site)) == 4
