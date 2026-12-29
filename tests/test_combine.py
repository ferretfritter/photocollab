"""Two entries for the same person made into one."""
from tests.test_app import BORN, TREE, detail, family, hide_family, people_in, person, set_born, set_details, set_family, suggest, tag, tags
from tests.test_app import site  # noqa: F401
from tests.test_tree import add_face, answer, page, reviews

EXACT = {"k": "day", "y": 1950, "m": 5, "d": 2}


def number(site, name):
    with site.app.state.db.read() as con:
        row = con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
        return row and row["id"]


def combine(site, who, gone, keep, **more):
    return who.post(f"/api/people/{number(site, gone)}/combine", json={"keep": number(site, keep), **more})


def two(site):
    """Someone in both photos, and the same person from an imported tree, who is in one."""
    tag(site.app.state, site.first, "Mary", "Bob")
    tag(site.app.state, site.second, "Mary Smith (1950)")
    faces = [add_face(site, site.first, "Mary", 90), add_face(site, site.second, "Mary Smith (1950)", 80)]
    set_family(site.owner, number(site, "Mary"), Bob="child")
    set_family(site.owner, number(site, "Mary Smith (1950)"), Bob="sibling", Ann="parent")
    return faces


def test_everything_goes_to_the_one_that_stays(site):
    faces = two(site)
    set_born(site, "Mary", {"k": "year", "y": 1950})
    set_born(site, "Mary Smith (1950)", EXACT)
    set_details(site, "Mary", "Baker", TREE)
    set_details(site, "Mary Smith (1950)", "Born in Ohio", TREE, "urn:x:7")
    keep = number(site, "Mary")
    found = site.owner.get(f"/api/people/{keep}/compare/{number(site, 'Mary Smith (1950)')}").json()
    assert [p["count"] for p in found["people"]] == [1, 1] and [p["face"] for p in found["people"]] == faces
    assert found["dates"] == [{"kind": "born", "better": 1}] and found["differ"] == [{"name": "Bob", "kinds": ["child", "sibling"]}]
    assert found["related"] is None and found["together"] == 0

    assert combine(site, site.owner, "Mary Smith (1950)", "Mary").json() == {"id": keep, "task": None}
    mary = person(site.owner, "Mary")
    assert (mary["id"], mary["count"], mary["born"]) == (keep, 2, EXACT) and number(site, "Mary Smith (1950)") is None
    assert mary["description"] == "Baker\n\nBorn in Ohio" and mary["links"] == [TREE, "urn:x:7"]
    assert family(site, "Mary") == {"Bob": "child", "Ann": "parent"} and family(site, "Bob") == {"Mary": "parent"}
    assert [f["name"] for f in detail(site.owner, site.second)["faces"]] == ["Mary"]
    site.app.state.writer.look()
    for photo in ("scan_0147.jpg", "scan_0148.jpg"):
        path = next(site.library.rglob(photo))
        assert "Mary" in people_in(path) and "Smith" not in str(tags(path))
        assert people_in(path)["Mary"]["PersonDescription"] == "Baker\n\nBorn in Ohio"


def test_the_dates_are_chosen_and_have_to_fit(site):
    two(site)
    set_born(site, "Mary", BORN)
    set_born(site, "Mary Smith (1950)", {"k": "year", "y": 1960})
    site.owner.put(f"/api/people/{number(site, 'Mary')}/died", json={"died": {"k": "year", "y": 1955}})
    assert combine(site, site.owner, "Mary Smith (1950)", "Mary", take=["born"]).status_code == 400  # after the death date
    assert person(site.owner, "Mary Smith (1950)")["count"] == 1
    assert combine(site, site.owner, "Mary Smith (1950)", "Mary", take=["name"]).status_code == 422
    assert combine(site, site.owner, "Mary", "Mary").status_code == 400
    assert combine(site, site.owner, "Mary", "Mary Smith (1950)", take=["born"]).status_code == 200
    assert person(site.owner, "Mary Smith (1950)")["born"] == BORN and not person(site.owner, "Mary")


def test_notes_that_are_too_long_together_are_not_cut(site):
    two(site)
    set_details(site, "Mary", "a" * 1500)
    set_details(site, "Mary Smith (1950)", "b" * 1500)
    assert "too long" in combine(site, site.owner, "Mary Smith (1950)", "Mary").json()["detail"]
    assert len(person(site.owner, "Mary Smith (1950)")["description"]) == 1500


def test_what_was_said_about_faces_and_suggested_goes_along(site):
    faces = two(site)
    with site.app.state.db.write() as con:  # the face of the one was said not to be the other
        con.execute("INSERT INTO face_rejects VALUES (?, 'Mary', 0)", (faces[1],))
        con.execute("INSERT INTO suggestions (photo_id, user_id, kind, value, status, created_at) VALUES (?, ?, 'person', ?, 'pending', 1)",
                    (site.first, site.users["Carol"], '"Mary Smith (1950)"'))
    set_family(site.carol, number(site, "Mary Smith (1950)"), Ann="parent", Bob="sibling", Zoe="cousin")
    assert combine(site, site.owner, "Mary Smith (1950)", "Mary").status_code == 200
    with site.app.state.db.read() as con:
        assert not con.execute("SELECT 1 FROM face_rejects").fetchone()
        assert con.execute("SELECT value FROM suggestions").fetchone()[0] == '"Mary"'
    [waits] = reviews(site).values()
    assert (waits["person"], waits["other"]) == ("Mary", "Zoe")


def test_likely_duplicates(site):
    two(site)
    tag(site.app.state, site.first, "Ann Lee")
    with site.app.state.db.write() as con:
        con.executemany("INSERT INTO people (name, born) VALUES (?, ?)", [("Ann Lee Jr.", '{"k": "year", "y": 1990}'), ("Ann Marie Lee", None), ("Zoé Kim", None), ("Zoe Kim", None)])
        con.execute("INSERT INTO people (name, born) VALUES ('Ann Lee (1930)', '{\"k\": \"year\", \"y\": 1930}')")
    found = site.owner.get("/api/people/same").json()
    names = {p["id"]: p["name"] for p in found["people"]}
    pairs = {frozenset(names[i] for i in pair) for pair in found["pairs"]}
    assert {frozenset(pair) for pair in (("Zoé Kim", "Zoe Kim"), ("Mary", "Mary Smith (1950)"), ("Ann Lee", "Ann Marie Lee"))} <= pairs
    assert frozenset(("Ann Lee Jr.", "Ann Lee (1930)")) not in pairs
    tag(site.app.state, site.first, "Mary Smith (1950)")  # two people in one photo
    found = site.owner.get("/api/people/same").json()
    assert not any({names[i] for i in pair} == {"Mary", "Mary Smith (1950)"} for pair in found["pairs"])


# ---- users ---------------------------------------------------------------

def test_a_user_combines_and_the_owner_approves(site):
    two(site)
    set_born(site, "Mary Smith (1950)", EXACT)
    keep, gone = number(site, "Mary"), number(site, "Mary Smith (1950)")
    suggest(site.carol, site.second, "description", "At the lake")
    assert combine(site, site.carol, "Mary Smith (1950)", "Mary").json() == {"id": keep, "task": None}
    seen = person(site.carol, "Mary")
    assert (seen["count"], seen["born"]) == (2, EXACT) and not person(site.carol, "Mary Smith (1950)")
    assert {one["name"]: one["kind"] for one in seen["family"]} == {"Bob": "child", "Ann": "parent"}
    assert {p["name"] for p in page(site.carol)["people"]} == {"Mary", "Bob", "Ann"}
    assert [f["name"] for f in detail(site.carol, site.second)["faces"]] == ["Mary"] and detail(site.carol, site.second)["people"] == ["Mary"]
    assert site.carol.get("/api/photos", params={"view": "person", "value": keep}).json()["total"] == 2
    assert site.carol.get(f"/api/people/{keep}/compare/{gone}").status_code == 404
    for other in (site.owner, site.ray):
        assert person(other, "Mary Smith (1950)")["count"] == 1 and person(other, "Mary")["born"] is None

    [change] = reviews(site).values()
    assert (change["kind"], change["person"], change["other"]) == ("combine", "Mary Smith (1950)", "Mary")
    assert answer(site, change).status_code == 200 and not reviews(site)
    assert person(site.ray, "Mary")["count"] == 2 and family(site, "Mary") == {"Bob": "child", "Ann": "parent"}
    assert not number(site, "Mary Smith (1950)") and not person(site.carol, "Mary")["answers"]


def test_the_owner_ignores_it_or_the_user_takes_it_back(site):
    two(site)
    combine(site, site.carol, "Mary Smith (1950)", "Mary")
    [change] = reviews(site).values()
    assert site.carol.delete(f"/api/people/changes/{change['id']}").status_code == 200 and person(site.carol, "Mary Smith (1950)")
    combine(site, site.carol, "Mary Smith (1950)", "Mary")
    [change] = reviews(site).values()
    assert answer(site, change, approve=False).status_code == 200
    assert person(site.carol, "Mary Smith (1950)")["count"] == 1
    [told] = person(site.carol, "Mary")["answers"]
    assert (told["kind"], told["kept"]) == ("combine", None) and not person(site.ray, "Mary")["answers"]


def test_one_after_the_other_and_two_users_the_other_way_around(site):
    two(site)
    combine(site, site.carol, "Mary Smith (1950)", "Mary")
    combine(site, site.carol, "Mary", "Bob")  # who then is all three
    assert person(site.carol, "Bob")["count"] == 2 and {p["name"] for p in page(site.carol)["people"]} == {"Bob", "Ann"}
    combine(site, site.ray, "Mary", "Mary Smith (1950)")
    changes = site.owner.get("/api/review/people").json()
    assert len(changes) == 3
    last = next(c for c in changes if c["other"] == "Bob")
    assert answer(site, last).status_code == 200  # the others are about Bob now
    assert {(c["person"], c["other"]) for c in site.owner.get("/api/review/people").json()} == {("Mary Smith (1950)", "Bob"), ("Bob", "Mary Smith (1950)")}
    assert person(site.carol, "Bob")["count"] == 2
    mine = next(c for c in site.owner.get("/api/review/people").json() if c["by"] == "Carol")
    assert answer(site, mine).status_code == 200 and not site.owner.get("/api/review/people").json()
    assert person(site.ray, "Bob")["count"] == 2


def test_who_may_combine_and_whom(site):
    hidden = site.ids["19811225_091500_sc.jpg"]
    tag(site.app.state, site.first, "Mary")
    tag(site.app.state, hidden, "Mary Secret")
    keep, gone = number(site, "Mary"), number(site, "Mary Secret")
    assert "Secret" not in site.carol.get("/api/people/same").text
    assert site.carol.get(f"/api/people/{keep}/compare/{gone}").status_code == 404
    assert combine(site, site.carol, "Mary Secret", "Mary").status_code == 404
    hide_family(site)
    assert site.carol.get("/api/people/same").status_code == 403 and combine(site, site.carol, "Mary", "Mary Secret").status_code == 403
