"""Family trees from GEDCOM files. All families in here are invented."""
import random
import time
import zipfile
import io

import pytest

from photocollab import gedcom, imports, tree
from tests.test_app import BORN, family, hide_family, person, set_family, tag
from tests.test_app import site  # noqa: F401
from tests.test_tree import page

HOLT = """0 HEAD
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Amos /HOLT/
2 GIVN Amos
2 SURN HOLT
1 BIRT
2 DATE ABT 1901
2 PLAC Springfield
1 DEAT
2 DATE 3 MAY 1970
1 NOTE Secret note
0 @I2@ INDI
1 NAME Clara /Finch/
1 BIRT
2 DATE MAR 1905
0 @I3@ INDI
1 NAME Mary /Holt/
1 BIRT
2 DATE 14 MAR 1950
0 @I4@ INDI
1 NAME Amos /Holt/
1 BIRT
2 DATE 1930
1 DEAT
2 DATE BEF 1999
0 @I5@ INDI
1 NAME Living /Holt/
0 @I6@ INDI
1 NAME Robert "Bob" /Lane/ Jr.
1 FAMS @F2@
0 @I7@ INDI
1 NAME Zed /Alone/
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 CHIL @I4@
1 CHIL @I5@
1 MARR
2 DATE 1925
0 @F2@ FAM
1 WIFE @I3@
0 TRLR
"""


def opened(client, text=HOLT, name="holt.ged"):
    answer = client.post(f"/api/family-tree/file?name={name}", content=text.encode() if isinstance(text, str) else text)
    assert answer.status_code == 200, answer.text
    return answer.json()


def bring_in(client, plan, **more):
    return client.post("/api/family-tree/import", json={"token": plan["token"], **more})


def everyone(client):
    return {p["name"]: p for p in page(client)["people"]}


# ---- reading files -------------------------------------------------------

def test_names_dates_and_families_are_read():
    found = gedcom.read(HOLT.encode())
    people = found.people
    assert [people[f"I{i}"].name for i in range(1, 8)] == ["Amos Holt", "Clara Finch", "Mary Holt", "Amos Holt", "", 'Robert "Bob" Lane Jr.', "Zed Alone"]
    assert people["I1"].born == {"k": "about", "y": 1901} and people["I1"].died == {"k": "day", "y": 1970, "m": 5, "d": 3}
    assert people["I2"].born == {"k": "month", "y": 1905, "m": 3} and people["I4"].died is None and found.odd_dates == 1
    assert sorted(found.families[1].parents) == ["I3", "I6"]  # one of them only says so in their own part


@pytest.mark.parametrize("text, date", [
    ("14 MAR 1931", {"k": "day", "y": 1931, "m": 3, "d": 14}), ("3 March 1931", {"k": "day", "y": 1931, "m": 3, "d": 3}), ("1638", {"k": "year", "y": 1638}),
    ("EST 1880", {"k": "about", "y": 1880}), ("BET 1880 AND 1885", {"k": "range", "y": 1880, "to": 1885}), ("BET JAN 1880 AND MAR 1880", {"k": "year", "y": 1880}),
    ("@#DGREGORIAN@ 2 JAN 1900", {"k": "day", "y": 1900, "m": 1, "d": 2}), ("JULIAN 2 JAN 1890", {"k": "about", "y": 1890}), ("11 FEB 1699/00", {"k": "day", "y": 1699, "m": 2, "d": 11}),
    ("INT 1900 (from a letter)", {"k": "year", "y": 1900}), ("BEF 1900", None), ("AFT 1900", None), ("31 FEB 1900", None), ("(long ago)", None), ("44 B.C.", None), ("@#DHEBREW@ 2 TVT 5758", None), ("1 1900", None), ("2999", None), ("", None)])
def test_dates_in_files(text, date):
    assert gedcom.date_of(text) == date


def test_older_encodings():
    text = "0 HEAD\r\n1 CHAR {}\r\n0 @I1@ INDI\r\n1 NAME Jörg /Müller/\r\n0 TRLR\r\n"
    name = lambda data: gedcom.read(data).people["I1"].name
    ansel = text.format("ANSEL").replace("ö", "\0").replace("ü", "\1").encode().replace(b"\0", b"\xe8o").replace(b"\1", b"\xe8u")
    for data in (text.format("UTF-8").encode("utf-8-sig"), text.format("UNICODE").encode("utf-16"), text.format("UNICODE").encode("utf-16-le"),
                 text.format("ANSI").encode("cp1252"), text.format("MACINTOSH").encode("mac_roman"), text.format("ANSEL").encode(), ansel):
        assert name(data) == "Jörg Müller"


def test_files_that_are_something_else(site):
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as file:
        file.writestr("holt.ged", HOLT)
    for data in (b"", b"hello", bytes(range(256)) * 10, b"0 HEAD\n0 TRLR\n", zipped.getvalue()):
        assert site.owner.post("/api/family-tree/file", content=data).status_code == 400
    chance = random.Random(1)
    for _ in range(300):  # damaged ones never fail in another way
        data = bytearray(HOLT.encode())
        for _ in range(12):
            at = chance.randrange(len(data))
            data[at:at + chance.randint(0, 9)] = bytes(chance.randrange(256) for _ in range(chance.randint(0, 4)))
        try:
            found = gedcom.read(bytes(data))
        except gedcom.NotATree:
            continue
        plan = imports.make_plan(found, [], set(), {}, {}, None)
        imports.shown(found, plan, [])
        imports.everyone(found)


# ---- the owner -----------------------------------------------------------

def test_the_owner_imports_a_tree(site):
    tag(site.app.state, site.first, "Mary Holt")
    plan = opened(site.owner)
    assert [(p["name"], p["here"]["name"], p["adds"]) for p in plan["same"]] == [("Mary Holt", "Mary Holt", {"born": "March 14, 1950"})]
    assert {p["name"] for p in plan["new"]} == {"Amos Holt (1901)", "Clara Finch", "Amos Holt (1930)", 'Robert "Bob" Lane Jr.'}
    assert plan["left_out"] == {"nameless": 1, "alone": 1, "far": 0, "dates": 1} and not page(site.owner)["people"]
    number = bring_in(site.owner, plan).json()["id"]
    assert family(site, "Mary Holt") == {"Amos Holt (1901)": "parent", "Clara Finch": "parent", 'Robert "Bob" Lane Jr.': "partner"}
    people = everyone(site.owner)
    assert people["Amos Holt (1901)"]["life"] == "about 1901 to 1970" and people["Amos Holt (1930)"]["family"][0]["kind"] == "parent" and len(people) == 5
    with site.app.state.db.read() as con:
        assert "Secret" not in "".join(con.iterdump())

    again = opened(site.owner)  # everyone is found again, also those with a year in their name
    assert len(again["same"]) == 5 and not again["new"] and not again["links"] and not again["dates"]
    assert bring_in(site.owner, again).status_code == 400

    mary = person(site.owner, "Mary Holt")["id"]
    site.owner.put(f"/api/people/{mary}/born", json={"born": {"k": "year", "y": 1951}})  # what was changed since stays
    assert [one["id"] for one in page(site.owner)["undoable"]] == [number]
    assert site.owner.post(f"/api/family-tree/imports/{number}/undo").status_code == 200
    assert not page(site.owner)["people"] and not page(site.owner)["undoable"] and person(site.owner, "Mary Holt")["born"] == {"k": "year", "y": 1951}
    assert site.owner.post(f"/api/family-tree/imports/{number}/undo").status_code == 400
    with site.app.state.db.read() as con:
        assert [row["name"] for row in con.execute("SELECT name FROM people")] == ["Mary Holt"]


def test_what_is_here_already_is_kept(site):
    tag(site.app.state, site.first, "Mary Holt", "Clara Finch")
    mary, clara = (person(site.owner, name)["id"] for name in ("Mary Holt", "Clara Finch"))
    site.owner.put(f"/api/people/{mary}/born", json={"born": {"k": "year", "y": 1950}})
    site.owner.put(f"/api/people/{clara}/born", json={"born": {"k": "year", "y": 1906}})
    set_family(site.owner, mary, **{"Clara Finch": "aunt"})
    plan = opened(site.owner)
    assert [p["name"] for p in plan["maybe"]] == ["Clara Finch"]  # a year apart, so the user says whether it is her
    plan |= site.owner.post("/api/family-tree/plan", json={"token": plan["token"], "same": {"I2": clara}}).json()
    assert {p["name"]: p["keeps"] for p in plan["same"]} == {"Mary Holt": [], "Clara Finch": [{"kind": "born", "file": "March 1905", "here": "1906"}]}
    assert plan["other_links"] == [{"person": "Clara Finch", "other": "Mary Holt", "file": "child", "here": "niece"}]
    assert bring_in(site.owner, plan, same={"I2": clara}).status_code == 200
    assert person(site.owner, "Mary Holt")["born"] == {"k": "day", "y": 1950, "m": 3, "d": 14}  # the same, only more exact
    assert person(site.owner, "Clara Finch")["born"] == {"k": "year", "y": 1906} and family(site, "Mary Holt")["Clara Finch"] == "aunt"


def test_people_can_be_chosen_and_left_out(site):
    tag(site.app.state, site.first, "Grandma")
    grandma = person(site.owner, "Grandma")["id"]
    plan = opened(site.owner)
    assert [p["name"] for p in plan["unmatched"]] == ["Grandma"] and ["I4", "Amos Holt, born 1930"] in plan["everyone"]
    choices = {"I2": grandma, "I1": -1, "I6": -1}
    seen = site.owner.post("/api/family-tree/plan", json={"token": plan["token"], "same": choices}).json()
    assert {p["name"] for p in seen["new"]} == {"Mary Holt", "Amos Holt"} and not seen["unmatched"]
    assert site.owner.post("/api/family-tree/plan", json={"token": plan["token"], "same": {"I2": grandma, "I3": grandma}}).status_code == 400
    assert site.owner.post("/api/family-tree/plan", json={"token": plan["token"], "same": {"I2": 12345}}).status_code == 400
    assert bring_in(site.owner, plan, same=choices).status_code == 200
    assert family(site, "Grandma") == {"Mary Holt": "child", "Amos Holt": "child"}


def test_brothers_and_sisters_stay_together_without_their_parents():
    found = gedcom.read(HOLT.encode())
    plan = imports.make_plan(found, [], set(), {}, {"I1": -1, "I2": -1}, 0)
    assert ("I3", "sibling", "I4") in plan.links


def rows(**people):
    """People who are here, as (born, died, first year of their photos, last year)."""
    return [{"id": i, "name": name.replace("_", " "), "born": f'{{"k": "year", "y": {born}}}' if born else None,
             "died": f'{{"k": "year", "y": {died}}}' if died else None, "first": first, "last": last}
            for i, (name, (born, died, first, last)) in enumerate(people.items(), 1)]


def matched(**people):
    sure, maybe = imports.match(gedcom.read(HOLT.encode()), rows(**people))
    return sure, maybe


def test_who_is_who():
    nothing = (None, None, None, None)
    assert matched(Amos_Holt=nothing) == ({}, {"I4": 1})  # it could be either
    assert matched(Amos_Holt=(1930, None, None, None)) == ({"I4": 1}, {})
    assert matched(Amos_Holt=(None, None, 1990, 1995)) == ({"I4": 1}, {})  # the other one had died
    assert matched(Mary_Holt=(1800, None, None, None)) == ({}, {})
    assert matched(Mary_Lane=nothing) == ({}, {"I3": 1})  # by the name of her husband
    assert matched(Clara_Holt=nothing, Bob=nothing) == ({}, {"I2": 1})
    assert matched(Robert_Lane=nothing)[1] == {"I6": 1}


# ---- users ---------------------------------------------------------------

def reviews(site):
    return site.owner.get("/api/review/imports").json()


def test_a_users_import_waits_for_the_owner(site):
    tag(site.app.state, site.first, "Mary Holt")
    plan = opened(site.carol)
    assert site.ray.post("/api/family-tree/plan", json={"token": plan["token"]}).status_code == 400  # it is Carol's
    assert bring_in(site.carol, plan).status_code == 200
    assert len(everyone(site.carol)) == 5 and person(site.carol, "Mary Holt")["born"] == BORN | {"y": 1950, "m": 3, "d": 14}
    assert not everyone(site.owner) and not everyone(site.ray) and not person(site.owner, "Mary Holt")["born"]
    assert [one["mine"] for one in page(site.carol)["imports"]] == [True] and [one["mine"] for one in page(site.ray)["imports"]] == [False]
    [one] = reviews(site)
    assert (one["file"], one["by"], one["people"], one["links"], one["left"]) == ("holt.ged", "Carol", 4, 6, 11)
    assert site.owner.get("/api/library").json()["review"] == 1 and not site.owner.get("/api/review/people").json()
    changes = site.owner.get(f"/api/review/people?import_id={one['id']}").json()
    ignored = next(c for c in changes if c["person"] == "Clara Finch" and c["kind"] == "born")
    site.owner.post(f"/api/people/changes/{ignored['id']}/decide", json={"approve": False})
    mary = person(site.owner, "Mary Holt")["id"]
    site.owner.put(f"/api/people/{mary}/born", json={"born": {"k": "year", "y": 1949}})  # which the import does not replace
    for who in (site.carol, site.ray):
        assert who.post(f"/api/family-tree/imports/{one['id']}/decide", json={"approve": True}).status_code == 403
    assert site.owner.post(f"/api/family-tree/imports/{one['id']}/decide", json={"approve": True}).json() == {"skipped": 1}
    people = everyone(site.ray)
    assert len(people) == 5 and people["Clara Finch"]["life"] == "" and people["Mary Holt"]["life"] == "born 1949" and not reviews(site)
    assert len(page(site.carol)["answers"]) == 1  # only what the owner answered by itself
    number = page(site.owner)["undoable"][0]["id"]
    assert site.owner.post(f"/api/family-tree/imports/{number}/undo").status_code == 200 and not everyone(site.owner)


def test_a_users_import_can_be_ignored_or_taken_back(site):
    tag(site.app.state, site.first, "Mary Holt")
    bring_in(site.carol, opened(site.carol))
    [one] = reviews(site)
    assert site.owner.post(f"/api/family-tree/imports/{one['id']}/decide", json={"approve": False}).status_code == 200
    seen = page(site.carol)
    assert not seen["people"] and seen["refused"] == ["holt.ged"] and not seen["answers"] and not page(site.ray)["refused"]
    bring_in(site.carol, opened(site.carol))
    [one] = reviews(site)
    assert site.ray.delete(f"/api/people/changes/{one['id']}?whole=true").status_code == 404
    assert site.carol.delete(f"/api/people/changes/{one['id']}?whole=true").status_code == 200
    assert not reviews(site) and not page(site.carol)["people"]


def test_who_may_import(site):
    hide_family(site)
    assert site.carol.post("/api/family-tree/file", content=HOLT).status_code == 403
    site.owner.patch(f"/api/users/{site.users['Ray']}", json={"can_suggest": False})
    assert site.ray.post("/api/family-tree/file", content=HOLT).status_code == 403


def test_people_in_photos_a_user_cannot_see_are_not_given_away(site):
    tag(site.app.state, site.ids["19811225_091500_sc.jpg"], "Mary Holt")
    assert "Mary Holt" not in {p["here"]["name"] for p in opened(site.carol)["same"]}
    assert "Mary Holt" in {p["here"]["name"] for p in opened(site.owner)["same"]}


# ---- large trees ---------------------------------------------------------

def large(count):
    lines, chance, couples, number, families = ["0 HEAD", "1 CHAR UTF-8"], random.Random(5), [(0, 1)], 2, []
    while number < count:
        after = []
        for couple in couples:
            children = range(number, number + 2 * chance.randint(1, 3), 2)
            families.append((couple, children))
            after += [(child, child + 1) for child in children]
            number += 2 * len(children)
        couples = after
    for i in range(number):
        lines += [f"0 @I{i}@ INDI", f"1 NAME {chance.choice(['Ann', 'Ben', 'Cy', 'Dee'])} /{chance.choice(['Oak', 'Elm', 'Ash'])}/", "1 BIRT", f"2 DATE {1700 + i % 300}"]
    for at, (couple, children) in enumerate(families):
        lines += [f"0 @F{at}@ FAM", f"1 HUSB @I{couple[0]}@", f"1 WIFE @I{couple[1]}@", *(f"1 CHIL @I{c}@" for c in children)]
    return "\n".join([*lines, "0 TRLR"]), number


def test_large_trees_bring_in_only_the_closest_family(site):
    text, _ = large(5000)
    began = time.time()
    plan = opened(site.owner, text)
    assert len(plan["new"]) > plan["most"] and bring_in(site.owner, plan).status_code == 400
    tag(site.app.state, site.first, "Grandma")
    chosen = {"I500": person(site.owner, "Grandma")["id"]}
    near = [site.owner.post("/api/family-tree/plan", json={"token": plan["token"], "same": chosen, "reach": reach}).json() for reach in (None, 1, 2)]
    assert near[0]["reach"] == 2 and 2 < len(near[1]["new"]) < len(near[2]["new"]) == len(near[0]["new"]) < 60
    assert bring_in(site.owner, plan, same=chosen).status_code == 200
    assert len(page(site.owner)["people"]) == len(near[0]["new"]) + 1 and time.time() - began < 30


def test_a_large_import_of_a_user_stays_quick(site):
    text, _ = large(1000)
    began = time.time()
    assert bring_in(site.carol, opened(site.carol, text)).status_code == 200
    assert site.carol.get("/api/library").status_code == 200
    [one] = reviews(site)
    assert site.owner.post(f"/api/family-tree/imports/{one['id']}/decide", json={"approve": True}).json() == {"skipped": 0}
    assert site.owner.post(f"/api/family-tree/imports/{one['id']}/undo").status_code == 200
    assert time.time() - began < 15
    with site.app.state.db.read() as con:
        assert not con.execute("SELECT count(*) FROM people").fetchone()[0]


def test_saying_no_to_a_match_lets_someone_else_match(site):
    tag(site.app.state, site.first, "Amos Holt")
    plan = opened(site.owner)
    assert [p["ref"] for p in plan["maybe"]] == ["I4"]
    plan = site.owner.post("/api/family-tree/plan", json={"token": plan["token"], "same": {"I4": 0}}).json()
    assert [p["ref"] for p in plan["same"]] == ["I1"] and not plan["maybe"]
