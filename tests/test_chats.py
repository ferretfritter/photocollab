"""Messages between users, which only the people in a conversation can read."""
import json

from tests.test_app import site  # noqa: F401


def start(client, users, text="Hello", name=""):
    return client.post("/api/chats", json={"users": users, "text": text, "name": name})


def send(client, chat, text):
    return client.post(f"/api/chats/{chat}/messages", json={"text": text})


def texts(client, chat):
    return [message["text"] for message in client.get(f"/api/chats/{chat}").json()["messages"]]


def unread(client):
    return client.get("/api/alerts").json()["messages"]


def read(client, chat):
    return client.post(f"/api/chats/{chat}/read", json={"id": client.get(f"/api/chats/{chat}").json()["messages"][-1]["id"]}).json()["unread"]


def test_two_people_have_one_conversation(site):
    chat = start(site.carol, [site.users["Ray"]], " Do you know\nthis dock? ").json()["id"]
    assert (unread(site.carol), unread(site.ray), unread(site.owner)) == (0, 1, 0)
    assert start(site.ray, [site.users["Carol"]], "Yes!").json()["id"] == chat
    assert texts(site.carol, chat) == ["Do you know\nthis dock?", "Yes!"]
    (listed,) = site.ray.get("/api/chats").json()
    assert [person["name"] for person in listed["people"]] == ["Carol"] and not listed["group"]
    assert listed["unread"] == 1 and listed["last"]["mine"] and listed["last"]["text"] == "Yes!"
    assert read(site.ray, chat) == 0 and unread(site.carol) == 1
    site.ray.post(f"/api/chats/{chat}/read", json={"id": 0})  # what was read stays read
    assert unread(site.ray) == 0
    assert start(site.owner, [site.users["Carol"]]).json()["id"] != chat


def test_only_the_people_in_it_see_a_conversation(site):
    chat = start(site.carol, [site.users["Ray"]], "Between us").json()["id"]
    message = site.carol.get(f"/api/chats/{chat}").json()["messages"][0]["id"]
    own = start(site.owner, [site.users["Ray"]]).json()["id"]
    for client in (site.owner, site.client(None)):
        answers = [client.get(f"/api/chats/{chat}"), send(client, chat, "x"), client.patch(f"/api/chats/{chat}", json={"add": [1]}),
                   client.post(f"/api/chats/{chat}/read", json={"id": 1}), client.post(f"/api/chats/{chat}/leave"),
                   client.delete(f"/api/chats/{chat}/messages/{message}"), client.delete(f"/api/chats/{own}/messages/{message}")]
        assert {answer.status_code for answer in answers} == {404 if client is site.owner else 401}
    assert [listed["id"] for listed in site.owner.get("/api/chats").json()] == [own]
    assert site.ray.delete(f"/api/chats/{chat}/messages/{message}").status_code == 404  # it is Carol's
    assert texts(site.ray, chat) == ["Between us"]


def test_the_record_does_not_say_what_was_written(site):
    group = start(site.carol, [site.users["Ray"], 1], "Very private", "Very secret").json()["id"]
    site.carol.patch(f"/api/chats/{group}", json={"name": "Still secret"})
    message = site.carol.get(f"/api/chats/{group}").json()["messages"][0]["id"]
    site.carol.delete(f"/api/chats/{group}/messages/{message}")
    with site.app.state.db.read() as con:
        kept = [dict(row) for row in con.execute("SELECT * FROM actions LEFT JOIN history ON action_id = actions.id WHERE kind LIKE '%chat' OR kind LIKE '%message'")]
    assert {(row["kind"], row["user_id"]) for row in kept} == {(kind, site.users["Carol"]) for kind in ("start_chat", "change_chat", "delete_message")}
    assert "private" not in json.dumps(kept) and "secret" not in json.dumps(kept)


def test_groups(site):
    group = start(site.carol, [site.users["Ray"], 1], "Who comes?", " Lake  trip ").json()["id"]
    assert (unread(site.ray), unread(site.owner)) == (1, 1)
    assert site.ray.get("/api/chats").json()[0]["name"] == "Lake trip"
    late = site.owner.post("/api/users", json={"username": "Ann", "password": "long enough"}).json()["id"]
    assert site.ray.patch(f"/api/chats/{group}", json={"name": "", "add": [late]}).status_code == 200
    ann = site.client("Ann")
    assert ann.get("/api/chats").json()[0]["last"] is None and unread(ann) == 0 and texts(ann, group) == []  # not what was written before
    send(site.owner, group, "Welcome")
    assert texts(ann, group) == ["Welcome"] and unread(ann) == 1 and texts(site.ray, group) == ["Who comes?", "Welcome"]

    assert ann.post(f"/api/chats/{group}/leave").status_code == 200
    assert ann.get("/api/chats").json() == [] and unread(ann) == 0 and send(ann, group, "x").status_code == 404
    for client in (site.ray, site.owner):
        client.post(f"/api/chats/{group}/leave")
    assert send(site.carol, group, "Anyone?").status_code == 400
    site.carol.post(f"/api/chats/{group}/leave")
    with site.app.state.db.read() as con:
        assert [con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("chats", "chat_users", "chat_messages")] == [0, 0, 0]


def test_taken_back_messages(site):
    chat = start(site.carol, [site.users["Ray"]], "One").json()["id"]
    assert read(site.ray, chat) == 0
    wrong = send(site.carol, chat, "Wrong").json()["id"]
    assert unread(site.ray) == 1
    assert site.carol.delete(f"/api/chats/{chat}/messages/{wrong}").status_code == 200
    assert unread(site.ray) == 0 and texts(site.ray, chat) == ["One"]
    send(site.carol, chat, "Two")  # it does not get the number of the one that is gone
    assert unread(site.ray) == 1


def test_what_is_refused(site):
    ray = site.users["Ray"]
    assert start(site.carol, [ray], "  ").status_code == 400
    assert start(site.carol, [ray], "x" * 5001).status_code == 400
    assert start(site.carol, [site.users["Carol"]]).status_code == 400
    assert start(site.carol, [999]).status_code == 400
    assert site.carol.get("/api/chats").json() == []  # nothing is left of those
    chat = start(site.carol, [ray]).json()["id"]
    assert site.carol.patch(f"/api/chats/{chat}", json={"add": [1]}).status_code == 400
    assert site.carol.post(f"/api/chats/{chat}/leave").status_code == 400
    site.owner.patch(f"/api/users/{ray}", json={"active": False})
    assert send(site.carol, chat, "Still there?").status_code == 400
    assert not site.carol.get("/api/chats").json()[0]["people"][0]["active"]
    assert [person["name"] for person in site.carol.get("/api/chats/people").json()] == ["Owner"]


def test_answers(site):
    chat = start(site.carol, [site.users["Ray"]], "Who is this?").json()["id"]
    other = start(site.carol, [1], "Elsewhere").json()["id"]
    asked, elsewhere = (site.carol.get(f"/api/chats/{one}").json()["messages"][0]["id"] for one in (chat, other))
    answer = lambda to: site.ray.post(f"/api/chats/{chat}/messages", json={"text": "Uncle Frank", "reply_to": to}).status_code
    assert (answer(asked), answer(elsewhere), answer(999)) == (200, 400, 400)
    assert [message["reply_to"] for message in site.carol.get(f"/api/chats/{chat}").json()["messages"]] == [None, asked]


def test_long_conversations_come_in_parts(site):
    chat = start(site.carol, [site.users["Ray"]], "0").json()["id"]
    for number in range(1, 120):
        send(site.carol, chat, str(number))
    page = site.ray.get(f"/api/chats/{chat}").json()
    assert page["more"] and [message["text"] for message in page["messages"]] == [str(n) for n in range(20, 120)]
    whole = site.ray.get(f"/api/chats/{chat}?limit=200").json()
    assert not whole["more"] and [message["text"] for message in whole["messages"]] == [str(n) for n in range(120)]


def test_pictures_are_only_for_the_owner(site):
    site.ray.put("/api/me/picture", content=(site.source / "box2/scan_0147.jpg").read_bytes())
    pictures = lambda client: {person["name"]: person["picture"] for person in client.get("/api/chats/people").json()}
    assert pictures(site.carol)["Ray"] is None and pictures(site.owner)["Ray"]
