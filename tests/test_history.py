"""Everything that anyone does is kept, with who did it, when, and enough to take it back."""
import json
import time

import numpy as np

from photocollab import claude, history, review, timeline
from tests.test_app import comment, detail, suggest, tag
from tests.test_faces import JUN, MARY, faces, like, site  # noqa: F401

TREE = "0 HEAD\n0 @A@ INDI\n1 NAME Tia\n1 BIRT\n2 DATE 1900\n0 @B@ INDI\n1 NAME Mary\n0 @F@ FAM\n1 WIFE @A@\n1 CHIL @B@"
BOX = {"x": .7, "y": .6, "w": .2, "h": .3}


def rows(site, sql, *args):
    with site.app.state.db.read() as con:
        return [dict(row) for row in con.execute(sql, args)]


def last(site, table):
    return rows(site, f"SELECT coalesce(max(id), 0) AS id FROM {table}")[0]["id"]


def columns(con, table):
    skipped = history.KEPT[table] | {column for where, column in history.SECRET if where == table}
    return [row["name"] for row in con.execute(f"PRAGMA table_info({table})") if row["name"] not in skipped]


def rounded(line):
    """SQLite keeps 15 digits of a number in JSON, so a time can differ by less than a millionth of a second."""
    return tuple(round(value, 5) if isinstance(value, float) else value for value in line)


def everything(site):
    """All that is in the database now, as far as the history keeps it."""
    with site.app.state.db.read() as con:
        return {table: sorted((rounded(row) for row in con.execute(f"SELECT {', '.join(columns(con, table))} FROM {table}")), key=repr)
                for table in history.KEPT}


def taken_back(site, since):
    """What `everything` would be if all that the history says about the time since then is turned back."""
    now = everything(site)
    with site.app.state.db.read() as con:
        names = {table: columns(con, table) for table in history.KEPT}
    for row in rows(site, "SELECT * FROM history WHERE id > ? ORDER BY id DESC", since):
        table, here = now[row["item"]], names[row["item"]]
        before, after = (json.loads(row[key]) if row[key] else None for key in ("before", "after"))
        old = rounded(before.get(name) for name in here) if before else None
        if "id" in here and row["change"] != "removed":
            (at,) = [i for i, line in enumerate(table) if line[here.index("id")] == row["row_id"]]
            line = table.pop(at)
            if before is not None:
                assert all(line[here.index(name)] == rounded([value])[0] for name, value in after.items() if name in here and (row["item"], name) not in history.SECRET)
                table.append(rounded(before.get(name, value) for name, value in zip(here, line)))
        else:
            if after:
                table.remove(rounded(after.get(name) for name in here))
            if old:
                table.append(old)
    return {table: sorted(lines, key=repr) for table, lines in now.items()}


def do(site, who, method, path, body=None, **more):
    response = getattr(who, method)(f"/api/{path}", **({"json": body} if body is not None else {}), **more)
    assert response.status_code == 200, (path, response.text)
    site.app.state.tasks.look()  # what is left to do for many photos
    return response.json()


def steps(site):
    """Everything that people can do, in an order in which it is possible. Each gives the kind of action and who does it."""
    owner, carol, ids = site.owner, site.carol, site.ids
    album = rows(site, "SELECT id FROM albums")[0]["id"]
    user = rows(site, "SELECT id FROM users WHERE role = 'relative'")[0]["id"]
    one, two, three = ids[1], ids[2], ids[3]

    def person(name):
        return rows(site, "SELECT id FROM people WHERE name = ?", name)[0]["id"]

    yield "change_profile", carol, lambda: do(site, carol, "patch", "me", {"first_name": "Carol", "email": "carol@example.com", "layout": "below"})
    yield "set_picture", carol, lambda: do(site, carol, "put", "me/picture", content=(site.source / "1.jpg").read_bytes())
    yield "remove_picture", carol, lambda: do(site, carol, "delete", "me/picture")
    yield "change_password", carol, lambda: do(site, carol, "post", "password", {"current": "long enough", "new": "longer than that"})
    yield "logout", carol, lambda: do(site, carol, "post", "logout")
    yield "login", carol, lambda: do(site, carol, "post", "login", {"username": "Carol", "password": "longer than that"})
    yield "suggest", carol, lambda: do(site, carol, "post", f"photos/{one}/suggestions/date", {"value": {"k": "year", "y": 1970}})
    yield "suggest", carol, lambda: do(site, carol, "post", f"photos/{one}/suggestions/date", {"value": {"k": "year", "y": 1971}})
    yield "decide", owner, lambda: do(site, owner, "post", f"suggestions/{last(site, 'suggestions')}/decide", {"approve": True})
    yield "undo", owner, lambda: do(site, owner, "post", "undo", {"ids": [last(site, "changes")]})
    yield "decide", owner, lambda: do(site, owner, "post", f"suggestions/{last(site, 'suggestions')}/decide", {"approve": False})
    yield "suggest", carol, lambda: do(site, carol, "post", f"photos/{two}/suggestions/description", {"value": "At the pool"})
    yield "undo_action", carol, lambda: do(site, carol, "post", f"history/{last(site, 'actions')}/undo")
    yield "suggest", carol, lambda: do(site, carol, "post", f"photos/{two}/suggestions/description", {"value": "At the lake"})
    yield "withdraw", carol, lambda: do(site, carol, "delete", f"suggestions/{last(site, 'suggestions')}")
    yield "add_comment", carol, lambda: do(site, carol, "post", f"photos/{two}/comments", {"text": "Who is this?"})
    yield "add_comment", owner, lambda: do(site, owner, "post", f"photos/{two}/comments", {"text": "Jun", "reply_to": last(site, "comments")})
    yield "edit_comment", owner, lambda: do(site, owner, "patch", f"comments/{last(site, 'comments')}", {"text": "June"})
    yield "edit_comment", carol, lambda: do(site, carol, "patch", f"comments/{last(site, 'comments') - 1}", {"text": "Who are they?"})
    yield "delete_comment", owner, lambda: do(site, owner, "delete", f"comments/{last(site, 'comments') - 1}")
    yield "add_comment", carol, lambda: do(site, carol, "post", f"photos/{two}/comments", {"text": "Thanks"})
    yield "delete_comment", carol, lambda: do(site, carol, "delete", f"comments/{last(site, 'comments')}")
    yield "download", carol, lambda: carol.get(f"/api/photos/{one}/file").raise_for_status()
    yield "download_many", carol, lambda: carol.get(f"/api/downloads/{do(site, carol, 'post', 'photos/download', {'ids': [one, two]})['key']}").raise_for_status()
    face = lambda photo, at=0: faces(owner, photo)[at]["id"]
    yield "suggest", carol, lambda: do(site, carol, "post", f"photos/{two}/suggestions/person", {"value": "Jun", "face": face(two, 1)})
    yield "approve_all", owner, lambda: do(site, owner, "post", f"photos/{two}/approve", {"ids": [last(site, "suggestions")]})
    yield "reject_name", owner, lambda: do(site, owner, "post", f"faces/{face(one)}/reject", {"name": "Ann", "everyone": True})
    yield "unreject_name", owner, lambda: do(site, owner, "post", "faces/unreject", {"name": "Ann", "ids": [face(one)]})
    yield "clear_guesses", owner, lambda: do(site, owner, "post", "faces/quiet")
    yield "suggest_again", owner, lambda: do(site, owner, "delete", "faces/quiet")
    yield "name_face", owner, lambda: do(site, owner, "post", f"faces/{face(one)}/name", {"name": "Mary"})
    yield "tend_task", owner, lambda: do(site, owner, "post", f"tasks/{last(site, 'tasks')}/undo")
    yield "name_face", owner, lambda: do(site, owner, "post", f"faces/{face(one)}/name", {"name": "Mary"})
    yield "name_face", owner, lambda: do(site, owner, "post", f"faces/{face(one)}/name", {"name": "Eve", "only": True})
    yield "undo", owner, lambda: do(site, owner, "post", "undo", {"ids": [last(site, "changes")]})
    yield "unname_face", owner, lambda: do(site, owner, "post", f"faces/{face(three)}/unname")
    yield "add_face", owner, lambda: do(site, owner, "post", f"photos/{three}/faces", BOX)
    yield "recognize_face", owner, lambda: do(site, owner, "post", f"faces/{last(site, 'faces')}/recognize")
    yield "forget_face", owner, lambda: do(site, owner, "delete", f"faces/{last(site, 'faces')}")
    yield "hide_face", owner, lambda: do(site, owner, "post", f"faces/{face(ids[5])}/hide", {"group": True})
    yield "show_faces", owner, lambda: do(site, owner, "post", "faces/show", {"ids": [last(site, "faces") - 1]})
    yield "remove_face", owner, lambda: do(site, owner, "post", f"faces/{face(two)}/remove")
    yield "find_more_faces", owner, lambda: do(site, owner, "post", f"photos/{ids[4]}/faces/search")
    yield "change_photos", owner, lambda: do(site, owner, "post", "photos/change", {"ids": [one, two], "description": "x",
                                                                                   "date": {"k": "month", "y": 1970, "m": 5}, "source": "box"})
    yield "change_photos", owner, lambda: do(site, owner, "post", "photos/change", {"ids": [two], "remove_person": "Jun"})
    yield "change_many", owner, lambda: do(site, owner, "post", "tasks/change", {"ids": [one, two, three], "location": {"name": "Lake", "lat": 1, "lon": 2}})
    yield "tend_task", owner, lambda: do(site, owner, "post", f"tasks/{last(site, 'tasks')}/undo")
    yield "set_birth_date", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}/born", {"born": {"k": "year", "y": 1950}})
    yield "undo_action", owner, lambda: do(site, owner, "post", f"history/{last(site, 'actions')}/undo")
    yield "set_birth_date", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}/born", {"born": {"k": "year", "y": 1950}})
    yield "set_death_date", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}/died", {"died": {"k": "year", "y": 2000}})
    yield "set_details", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}/details", {"description": "Aunt", "links": ["https://example.com"]})
    family = [{"name": "Jun", "kind": "cousin"}, {"name": "Ada", "kind": "child"}]
    yield "set_family", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}/family", {"family": family})
    yield "set_family", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}/family", {"family": [{"name": "Jun", "kind": "sibling"}]})
    yield "edit_person", owner, lambda: do(site, owner, "put", f"people/{person('Mary')}", {"born": {"k": "year", "y": 1949}, "description": "My aunt"})
    yield "edit_person", carol, lambda: do(site, carol, "put", f"people/{person('Mary')}", {"died": {"k": "year", "y": 2001}})
    change = lambda kind: rows(site, "SELECT id FROM person_changes WHERE kind = ? ORDER BY id DESC", kind)[0]["id"]
    yield "set_birth_date", carol, lambda: do(site, carol, "put", f"people/{person('Mary')}/born", {"born": {"k": "year", "y": 1951}})
    yield "set_death_date", carol, lambda: do(site, carol, "put", f"people/{person('Mary')}/died", {"died": None})
    yield "set_details", carol, lambda: do(site, carol, "put", f"people/{person('Mary')}/details", {"description": "Aunt Mary", "links": []})
    yield "set_family", carol, lambda: do(site, carol, "put", f"people/{person('Mary')}/family", {"family": [{"name": "Ida", "kind": "parent"}]})
    yield "withdraw_person", carol, lambda: do(site, carol, "delete", f"people/changes/{change('died')}")
    for kind in ("born", "links", "family"):
        yield "decide_person", owner, lambda: do(site, owner, "post", f"people/changes/{change(kind)}/decide", {"approve": True})
    yield "decide_person", owner, lambda: do(site, owner, "post", f"people/changes/{change('description')}/decide", {"approve": False})
    opened = lambda who, name: do(site, who, "post", "family-tree/file", content=TREE.replace("Tia", name))["token"]
    imported = lambda who, name: do(site, who, "post", "family-tree/import", {"token": opened(who, name)})
    yield "import_tree", owner, lambda: imported(owner, "Tia")
    yield "undo_import", owner, lambda: do(site, owner, "post", f"family-tree/imports/{last(site, 'tree_imports')}/undo")
    yield "import_tree", carol, lambda: imported(carol, "Uma")
    yield "withdraw_person", carol, lambda: do(site, carol, "delete", f"people/changes/{last(site, 'tree_imports')}?whole=true")
    yield "import_tree", carol, lambda: imported(carol, "Via")
    yield "decide_import", owner, lambda: do(site, owner, "post", f"family-tree/imports/{last(site, 'tree_imports')}/decide", {"approve": True})
    yield "combine_people", carol, lambda: do(site, carol, "post", f"people/{person('Ida')}/combine", {"keep": person("Mary")})
    yield "decide_person", owner, lambda: do(site, owner, "post", f"people/changes/{change('combine')}/decide", {"approve": False})
    yield "combine_people", carol, lambda: do(site, carol, "post", f"people/{person('Via')}/combine", {"keep": person("Ida")})
    yield "decide_person", owner, lambda: do(site, owner, "post", f"people/changes/{change('combine')}/decide", {"approve": True})
    yield "combine_people", owner, lambda: do(site, owner, "post", f"people/{person('Ida')}/combine", {"keep": person("Mary")})
    yield "rename_person", owner, lambda: do(site, owner, "patch", f"people/{person('Mary')}", {"name": "Maria"})
    yield "rename_person", owner, lambda: do(site, owner, "patch", f"people/{person('Maria')}", {"name": "Jun"})
    asked = lambda: last(site, "event_changes")
    made = lambda: last(site, "events")
    year = {"k": "year", "y": 1970}
    yield "add_event", carol, lambda: do(site, carol, "post", "timeline", {"name": "Picnic", "add": [one, two]})
    yield "change_event", carol, lambda: do(site, carol, "patch", f"timeline/{timeline.NEW + asked()}", {"name": "The picnic", "remove": [two]})
    yield "withdraw_event", carol, lambda: do(site, carol, "delete", f"timeline/{timeline.NEW + asked()}/changes")
    yield "add_event", carol, lambda: do(site, carol, "post", "timeline", {"name": "Picnic", "date": year, "add": [one]})
    yield "decide_event", owner, lambda: do(site, owner, "post", f"timeline/changes/{asked()}/decide", {"approve": True, "name": "Lake picnic"})
    yield "change_event", carol, lambda: do(site, carol, "patch", f"timeline/{made()}", {"details": "By the water", "add": [two]})
    yield "decide_event", owner, lambda: do(site, owner, "post", f"timeline/changes/{asked()}/decide", {"approve": False})
    yield "delete_event", carol, lambda: do(site, carol, "delete", f"timeline/{made()}")
    yield "decide_event", owner, lambda: do(site, owner, "post", f"timeline/changes/{asked()}/decide", {"approve": True})
    yield "add_event", owner, lambda: do(site, owner, "post", "timeline", {"name": "Wedding", "add": [one, three]})
    yield "change_event", owner, lambda: do(site, owner, "patch", f"timeline/{made()}", {"name": "The wedding", "date": year, "add": [two], "remove": [one]})
    yield "delete_event", owner, lambda: do(site, owner, "delete", f"timeline/{made()}")
    yield "add_album", carol, lambda: do(site, carol, "post", "albums", {"name": "Mine", "add": [one]})
    mine = lambda: last(site, "albums")
    yield "change_album", carol, lambda: do(site, carol, "patch", f"albums/{mine()}", {"name": "Ours", "add": [two], "remove": [one]})
    yield "withdraw_album", carol, lambda: do(site, carol, "delete", f"albums/{mine()}/changes")
    yield "change_album", carol, lambda: do(site, carol, "patch", f"albums/{mine()}", {"name": "Ours", "add": [two]})
    yield "delete_album", carol, lambda: do(site, carol, "delete", f"albums/{mine()}")

    def waiting(*kinds):
        return [row["id"] for row in rows(site, "SELECT * FROM album_changes WHERE status = 'pending'") if row["kind"] in kinds]

    yield "decide_album", owner, lambda: do(site, owner, "post", f"albums/{mine()}/decide", {
        "approve": waiting("name", "add"), "ignore": waiting("delete"), "name": "Everyone's"})
    yield "add_album", owner, lambda: do(site, owner, "post", "albums", {"name": "Box 2"})
    yield "change_album", owner, lambda: do(site, owner, "patch", f"albums/{album}", {"name": "Lakes", "add": [three], "remove": [two], "users": []})
    yield "change_user", owner, lambda: do(site, owner, "patch", f"users/{user}", {"albums": [album], "can_comment": False, "all_photos": True, "password": "another one"})
    yield "delete_album", owner, lambda: do(site, owner, "delete", f"albums/{album}")
    yield "add_user", owner, lambda: do(site, owner, "post", "users", {"username": "Ray", "password": "long enough"})
    group = lambda: last(site, "chats")
    others = [row["id"] for row in rows(site, "SELECT id FROM users WHERE role = 'relative'")]
    yield "start_chat", owner, lambda: do(site, owner, "post", "chats", {"users": others, "name": "Reunion", "text": "Hello"})
    yield "send_message", owner, lambda: do(site, owner, "post", f"chats/{group()}/messages", {"text": "Who comes?"})
    yield "delete_message", owner, lambda: do(site, owner, "delete", f"chats/{group()}/messages/{last(site, 'chat_messages')}")
    yield "change_chat", owner, lambda: do(site, owner, "patch", f"chats/{group()}", {"name": "Summer reunion"})
    yield "leave_chat", owner, lambda: do(site, owner, "post", f"chats/{group()}/leave")
    yield "login", carol, lambda: do(site, carol, "post", "login", {"username": "Carol", "password": "another one"})  # the owner changed it
    yield "start_chat", carol, lambda: do(site, carol, "post", "chats", {"users": [1, others[-1]], "name": "Us", "text": "Hi"})
    yield "send_message", carol, lambda: do(site, carol, "post", f"chats/{group()}/messages", {"text": "Hello?"})
    yield "delete_message", carol, lambda: do(site, carol, "delete", f"chats/{group()}/messages/{last(site, 'chat_messages')}")
    yield "change_chat", carol, lambda: do(site, carol, "patch", f"chats/{group()}", {"name": "All of us"})
    yield "leave_chat", carol, lambda: do(site, carol, "post", f"chats/{group()}/leave")
    yield "delete_user", owner, lambda: do(site, owner, "delete", f"users/{last(site, 'users')}")
    yield "forgot_password", None, lambda: do(site, owner, "post", "forgot", {"name": "Carol"})
    yield "ignore_reset", owner, lambda: do(site, owner, "delete", f"users/{user}/reset")
    link = lambda: do(site, owner, "post", f"users/{user}/reset")["link"].split("=")[1]
    yield "make_reset_link", owner, link
    token = link()
    yield "reset_password", carol, lambda: do(site, carol, "post", "reset", {"token": token, "password": "a third password"})
    yield "event_done", owner, lambda: do(site, owner, "post", "events/done", {"ids": [one, two]})
    yield "event_again", owner, lambda: do(site, owner, "post", "events/again", {"ids": [one, two]})
    yield "delete_photos", owner, lambda: do(site, owner, "post", "photos/delete", {"ids": [one, two]})
    yield "restore_photos", owner, lambda: do(site, owner, "post", "photos/restore", {"ids": [two]})
    yield "find_location", owner, lambda: do(site, owner, "post", f"photos/{two}/find-location", {"hint": ""})
    yield "ask_claude", owner, lambda: do(site, owner, "post", f"photos/{two}/questions", {"question": "When?"})
    yield "scan", owner, lambda: do(site, owner, "post", "scan")
    yield "retry", owner, lambda: do(site, owner, "post", "retry")
    yield "erase_photos", owner, lambda: do(site, owner, "post", "tasks/erase", {"ids": [one]})


def test_everything_anyone_does_is_kept_and_can_be_taken_back(site, monkeypatch):
    site.finder.look()
    site.finder.engine.drawn, site.finder.engine.more = list(JUN), [
        type(face)(.6, .6, .2, .3, 50, np.eye(8, dtype=np.float32)[7]) for face in site.finder.engine.find(site.source / "1.jpg")]
    site.app.state.claude.key = "key"

    def no_answer(*_):
        raise claude.Failed("No answer.")

    monkeypatch.setattr(site.app.state.claude, "ask", no_answer)
    who = {None: None, site.owner: 1, site.carol: rows(site, "SELECT id FROM users WHERE role = 'relative'")[0]["id"]}
    done = {row["kind"] for row in rows(site, "SELECT kind FROM actions WHERE user_id = 1")}
    assert "setup" in done
    for kind, client, step in steps(site):
        before, since, action, began = everything(site), last(site, "history"), last(site, "actions"), time.time()
        step()
        new = rows(site, "SELECT * FROM actions WHERE id > ? AND kind NOT IN ('import', 'faces', 'app')", action)
        assert [(row["kind"], row["user_id"]) for row in new] == [(kind, who[client])]
        assert began <= new[0]["at"] <= time.time()
        if kind != "erase_photos":
            assert taken_back(site, since) == before, kind
        changed = rows(site, "SELECT * FROM history WHERE id > ?", since)
        assert all(abs(row["at"] - time.time()) < 60 and (row["action_id"] == new[0]["id"] or kind in ("find_more_faces", "scan", "retry"))
                   for row in changed)
        assert changed or kind in ("forgot_password", "make_reset_link", "ignore_reset", "login", "logout", "download", "download_many", "find_location", "ask_claude", "scan", "retry"), kind
        done.add(kind)
    assert done == set(history.ACTIONS), "add a step above for each new action"


def test_nothing_a_user_does_is_final_before_the_owner_approves(site, monkeypatch):
    """The rule of the owner: everything a user changes waits, except what is in review.FREE."""
    routes = [route for route in site.app.routes if getattr(route, "methods", None) and route.methods - {"GET", "HEAD"}]
    name_of = lambda call: getattr(call, "__name__", "")
    for_all = {name_of(route.endpoint) for route in routes if "owner" not in {name_of(d.call) for d in route.dependant.dependencies}}
    asked = for_all - history.QUESTIONS - {"setup"}  # the first person who sets up the app is the owner
    assert asked == review.WAITS | set(review.FREE), "a request that users can do either waits for the owner or is in review.FREE"
    site.finder.look()
    own = {"users", "comments", "chats", "chat_users", "chat_messages", "suggestions", "album_changes", "person_changes", "event_changes", "tree_imports"}  # a user's account, comments and messages, and what waits
    tried = set()
    for kind, client, step in steps(site):
        if client not in (site.carol, None):  # None is someone who is not signed in
            if kind not in ("find_location", "ask_claude", "find_more_faces", "add_face", "recognize_face", "forget_face", "show_faces"):
                step()
            continue
        before, files = everything(site), {p: p.read_bytes() for p in site.library.rglob("*") if p.is_file()}
        step()
        after = everything(site)
        changed = {table for table in after if after[table] != before[table]}
        assert not changed - own - ({"albums", "album_photos"} if kind == "add_album" else set()), kind
        assert files == {p: p.read_bytes() for p in site.library.rglob("*") if p.is_file()}, kind
        tried.add(kind)
    assert tried >= asked, "add a step above for each request that users can do"


def test_every_request_and_table_is_known(site):
    """A new request that changes something belongs in history.ACTIONS, and a new table in history.KEPT, or in the lists beside them."""
    asked = {route.endpoint.__name__ for route in site.app.routes if getattr(route, "methods", None) and route.methods - {"GET", "HEAD"}}
    assert asked | {"download", "download_many"} == set(history.ACTIONS) | history.QUESTIONS
    tables = {row["name"] for row in rows(site, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'")}
    assert tables == set(history.KEPT) | history.NOT_KEPT and not set(history.KEPT) & history.NOT_KEPT


def test_what_the_app_does_by_itself_is_told_apart(site):
    site.finder.look()
    face = faces(site.owner, site.ids[1])[0]["id"]
    site.owner.post(f"/api/faces/{face}/name", json={"name": "Mary"})
    named = "SELECT DISTINCT kind, user_id FROM actions JOIN history ON action_id = actions.id WHERE item = 'photo_people' AND photo_id = ?"
    assert not rows(site, named, site.ids[3])
    site.app.state.tasks.look()  # the other photos follow later, as part of what the owner asked
    assert rows(site, named, site.ids[3]) == [{"kind": "name_face", "user_id": 1}]

    site.looks[6] = [like(MARY, np.eye(8)[5], .9)]
    with site.app.state.db.write() as con:
        con.execute("DELETE FROM face_scans WHERE photo_id = ?", (site.ids[6],))
    site.finder.look()
    assert detail(site.owner, site.ids[6])["people"] == ["Mary"]
    assert rows(site, named, site.ids[6]) == [{"kind": "faces", "user_id": None}]
    assert {row["kind"] for row in rows(site, "SELECT kind FROM actions WHERE user_id IS NULL")} <= set(history.BY_ITSELF)


def test_what_did_not_happen_is_not_kept(site):
    before = last(site, "actions"), last(site, "history")
    photo = site.ids[1]
    assert site.owner.post("/api/photos/change", json={"ids": [photo], "date": {"k": "year", "y": 1}}).status_code == 400
    assert site.owner.post(f"/api/photos/{photo}/comments", json={"text": " "}).status_code == 400
    assert site.carol.post("/api/photos/delete", json={"ids": [photo]}).status_code == 403
    assert site.carol.post("/api/login", json={"username": "Carol", "password": "wrong password"}).status_code == 401
    assert site.owner.post(f"/api/photos/{photo}/path", json={"value": {"k": "year", "y": 1970}}).status_code == 200  # only a question
    assert site.carol.get(f"/api/photos/{photo}/file/1.jpg", params={"v": "1"}).status_code == 200  # only gets ready for a drag
    assert site.carol.get(f"/api/photos/{photo}/file", headers={"Range": "bytes=5-"}).status_code == 206  # the rest of a download
    assert (last(site, "actions"), last(site, "history")) == before


def test_undoing_says_what_it_undid(site):
    changed = site.owner.post("/api/photos/change", json={"ids": [site.ids[1]], "description": "x"}).json()["changes"]
    action = last(site, "actions")
    site.owner.post("/api/undo", json={"ids": changed})
    assert json.loads(rows(site, "SELECT target FROM actions ORDER BY id DESC LIMIT 1")[0]["target"]) == {"about": [action]}


def test_no_secrets_and_nothing_about_photos_deleted_for_good(site):
    photo = site.ids[1]
    site.owner.post("/api/photos/change", json={"ids": [photo], "description": "Very private"})
    tag(site.app.state, photo, "Zoe")
    comment(site.carol, photo, "Also private")
    site.owner.post("/api/photos/delete", json={"ids": [photo]})
    site.owner.post("/api/tasks/erase", json={"ids": [photo]})
    site.app.state.tasks.look()
    kept = rows(site, "SELECT * FROM history JOIN actions ON actions.id = action_id")
    about = [row for row in kept if row["photo_id"] == photo]
    assert {row["kind"] for row in about} >= {"change_photos", "add_comment", "delete_photos", "erase_photos"}
    (gone,) = [json.loads(row["before"]) for row in about if row["before"]]
    assert gone["original"] == "1.jpg" and not any(row["after"] for row in about)
    text = json.dumps(kept)
    assert "private" not in text and "$" not in text.replace("$.", "")  # password hashes have one
