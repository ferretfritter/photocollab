"""Asking Claude about a photo, with a stand-in for Anthropic's service."""
import json
import time

import pytest

from photocollab import questions
from tests.test_app import detail, site  # noqa: F401
from tests.test_locate import claude  # noqa: F401

NO_DATE = {"kind": "none", "year": 0, "last_year": 0, "month": 0, "day": 0, "season": "none", "certainty": "guess"}
CAR = {"answer": "Probably the late 1950s.", "clues": ["The car on the left is a 1957 model.", " "],
       "date": {**NO_DATE, "kind": "range", "year": 1957, "last_year": 1960, "certainty": "likely"}}


def ask(site, question, photo=None):  # noqa: F811
    path = f"/api/photos/{photo or site.first}/questions"
    state = site.owner.post(path, json={"question": question}).json()
    until = time.time() + 20
    while state["running"] and time.time() < until:
        time.sleep(.02)
        state = site.owner.get(path).json()
    return state


def test_claude_helps_to_date_a_photo(site, claude):  # noqa: F811
    claude.said = CAR
    state = ask(site, "When was this photo taken?")
    [answer] = state["answers"]
    assert (state["problem"], state["asked"], answer["question"]) == (None, None, "When was this photo taken?")
    assert answer["answer"] == "Probably the late 1950s." and answer["clues"] == ["The car on the left is a 1957 model."]
    assert answer["date"] == {"value": {"k": "range", "y": 1957, "to": 1960}, "label": "1957 to 1960", "certainty": "likely"}
    before = detail(site.owner, site.first)["date"]
    assert before != answer["date"]["value"]  # nothing changes until the owner accepts it
    assert site.owner.post("/api/photos/change", json={"ids": [site.first], "date": answer["date"]["value"]}).status_code == 200
    assert detail(site.owner, site.first)["date_label"] == "1957 to 1960"


def test_a_next_question_goes_along_with_the_last_ones(site, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(questions, "REMEMBERED", 2)
    site.owner.post("/api/photos/change", json={"ids": [site.first], "date": {"k": "year", "y": 1978}, "description": "private words"})
    claude.said = CAR
    for number in range(4):
        state = ask(site, f"Question {number}?")
    assert [one["question"] for one in state["answers"]] == [f"Question {number}?" for number in range(4)]
    messages = json.loads(claude.asked[-1].content)["messages"]
    assert [one["role"] for one in messages] == ["user", "assistant", "user", "assistant", "user"]
    picture, date, first = messages[0]["content"]
    assert picture["type"] == "image" and "1978" in date["text"] and first["text"] == "Question 1?"
    assert "1957 to 1960" in messages[1]["content"][0]["text"] and messages[-1]["content"][0]["text"] == "Question 3?"
    assert sum(part["type"] == "image" for one in messages for part in one["content"]) == 1
    assert b"private" not in claude.asked[-1].content and b"scan_0147" not in claude.asked[-1].content


@pytest.mark.parametrize("said, value", [
    ({}, None), ({"kind": "day", "year": 1962, "month": 7, "day": 4}, {"k": "day", "y": 1962, "m": 7, "d": 4}),
    ({"kind": "day", "year": 1962, "month": 2, "day": 30}, None), ({"kind": "month", "year": 1962, "month": 7}, {"k": "month", "y": 1962, "m": 7}),
    ({"kind": "season", "year": 1962, "season": "summer"}, {"k": "season", "y": 1962, "s": 7}), ({"kind": "season", "year": 1962}, None),
    ({"kind": "about", "year": 1962}, {"k": "about", "y": 1962}), ({"kind": "year", "year": 2999}, None),
    ({"kind": "range", "year": 1962, "last_year": 1962}, {"k": "year", "y": 1962}), ({"kind": "range", "year": 1965, "last_year": 1962}, None)])
def test_dates_that_claude_suggests(said, value):
    found = questions.date_of({**NO_DATE, **said})
    assert (found and found["value"]) == value


def test_a_question_without_an_answer_can_be_asked_again(site, claude):  # noqa: F811
    claude.said, claude.fails = CAR, (400, "Your credit balance is too low")
    state = ask(site, "Which car is this?")
    assert "credit balance" in state["problem"] and state["asked"] == "Which car is this?" and not state["answers"]
    claude.fails = None
    state = ask(site, "Which car is this?")
    assert state["problem"] is None and len(state["answers"]) == 1


def test_one_question_at_a_time(site, claude):  # noqa: F811
    claude.said = CAR
    claude.go.clear()
    path = f"/api/photos/{site.first}/questions"
    assert site.owner.post(path, json={"question": "One?"}).json()["asked"] == "One?"
    again = site.owner.post(path, json={"question": "Two?"})
    assert again.status_code == 400 and "still answering" in again.json()["detail"]
    claude.go.set()
    while site.owner.get(path).json()["running"]:
        time.sleep(.02)
    assert [one["question"] for one in site.owner.get(path).json()["answers"]] == ["One?"]


def test_only_the_owner_can_ask(site, claude):  # noqa: F811
    path = f"/api/photos/{site.first}/questions"
    assert site.carol.post(path, json={"question": "When?"}).status_code == site.carol.get(path).status_code == 403
    assert site.client(None).post(path, json={"question": "When?"}).status_code == 401
    assert site.owner.post("/api/photos/999/questions", json={"question": "When?"}).status_code == 404
    assert site.owner.post(path, json={"question": "  "}).status_code == 400
    site.app.state.claude.key = ""
    assert "not connected" in site.owner.post(path, json={"question": "When?"}).json()["detail"] and not claude.asked
