"""Asking Claude where a photo was taken, with a stand-in for Anthropic's service."""
import base64
import io
import json
import threading
import time

import httpx2
import pytest
from anthropic import DefaultHttpxClient
from PIL import Image

from photocollab import addresses, locate
from photocollab import claude as claude_module
from tests.test_app import detail, site, tag  # noqa: F401

PIER = {"found": True, "summary": "The sign says Santa Monica Pier.", "name": "Santa Monica Pier", "address": "Santa Monica Pier, Santa Monica, California",
        "lat": 34.01, "lon": -118.5, "certainty": "sure", "within_km": .2,
        "camera": {"certainty": "likely", "lat": 34.012, "lon": -118.5, "heading": 175, "pitch": 5, "width": 50, "facing": "the arched sign", "facing_lat": 34.01, "facing_lon": -118.5}}


@pytest.fixture
def claude(site, monkeypatch):  # noqa: F811
    """Answers with `said`, or with the error `fails`, and keeps what was `asked`."""
    class Claude:
        said, stop, fails, asked, go = PIER, "end_turn", None, [], threading.Event()

        def answer(self, request):
            self.go.wait(10)
            self.asked.append(request)
            if self.fails:
                status, message = self.fails
                return httpx2.Response(status, json={"type": "error", "error": {"type": "error", "message": message}})
            return httpx2.Response(200, json={
                "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "stop_reason": self.stop, "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1}, "content": [{"type": "text", "text": json.dumps(self.said)}] if self.said else []})

        def ask(self, photo, hint=""):
            path = f"/api/photos/{photo}/find-location"
            state = site.owner.post(path, json={"hint": hint}).json()
            until = time.time() + 20
            while state["running"] and time.time() < until:
                time.sleep(.02)
                state = site.owner.get(path).json()
            return state
    service = Claude()
    service.asked = []
    service.go = threading.Event()
    service.go.set()
    site.app.state.claude.key = "sk-test"
    site.app.state.claude.http_client = DefaultHttpxClient(transport=httpx2.MockTransport(service.answer))
    monkeypatch.setattr(addresses, "PAUSE", 0)
    monkeypatch.setattr(addresses, "fetch", lambda *_, **__: [])
    return service


def test_claude_says_where_a_photo_was_taken(site, claude):  # noqa: F811
    site.owner.post("/api/photos/change", json={"ids": [site.first], "date": {"k": "year", "y": 1978}, "description": "private words"})
    tag(site.app.state, site.first, "Somebody")
    state = claude.ask(site.first, "our trip")
    assert state["problem"] is None and state["answer"]["summary"] == PIER["summary"] and state["answer"]["certainty"] == "sure"
    place = state["answer"]["place"]
    assert (place["name"], place["lat"], place["lon"]) == ("Santa Monica Pier", 34.01, -118.5)

    [request] = claude.asked
    body = json.loads(request.content)
    picture, words = body["messages"][0]["content"]
    assert request.headers["authorization"] == "Bearer sk-test" and body["model"] == "claude-opus-5-6" and body["fallbacks"] == "default"
    assert "1978" in words["text"] and "our trip" in words["text"]
    data = base64.b64decode(picture["source"]["data"])
    assert not Image.open(io.BytesIO(data)).getexif()
    assert not any(word in request.content.decode() + str(data) for word in ("Somebody", "private", "scan_0147"))  # nothing else is sent

    assert detail(site.owner, site.first)["location"] is None  # until the owner accepts it
    assert site.owner.get(f"/api/photos/{site.first}/find-location").json() == state and len(claude.asked) == 1  # kept
    assert site.owner.post("/api/photos/change", json={"ids": [site.first], "location": place}).status_code == 200
    assert detail(site.owner, site.first)["location"]["label"] == "Santa Monica Pier"


def test_claude_gets_the_largest_picture_it_can_use(tmp_path, monkeypatch):
    def sent(width, height, **options):
        Image.effect_noise((width, height), 90).convert("RGB").save(tmp_path / "scan.png", **options)
        return Image.open(io.BytesIO(claude_module.picture_of(tmp_path / "scan.png")))
    assert sent(4000, 3000).size == (2576, 1932) and sent(60, 40).size == (60, 40)  # never made larger
    turned = Image.Exif()
    turned[0x0112] = 6
    picture = sent(400, 300, exif=turned)
    assert picture.size == (300, 400) and not picture.getexif()
    Image.new("RGB", (60, 40)).save(tmp_path / "said.jpg", comment="private", xmp=b"private", exif=turned)
    assert b"private" not in claude_module.picture_of(tmp_path / "said.jpg")
    full = len(claude_module.picture_of(tmp_path / "scan.png"))
    monkeypatch.setattr(claude_module, "HEAVIEST", full - 1)
    assert len(claude_module.picture_of(tmp_path / "scan.png")) < full


def test_the_address_lookup_makes_the_pin_exact(site, claude, monkeypatch):  # noqa: F811
    def pier_at(lat, lon):
        monkeypatch.setattr(addresses, "fetch", lambda *_, **__: [{"lat": lat, "lon": lon, "display_name": "Santa Monica Pier", "address": {"city": "Santa Monica", "state": "California", "country": "United States"}}])
        site.app.state.locator.lookup._known.clear()
        return claude.ask(site.first)["answer"]["place"]
    assert (found := pier_at("34.0083", "-118.4988"))["lat"] == 34.0083 and found["area"]["town"] == "Santa Monica"
    camera = claude.ask(site.first)["answer"]["camera"]  # what the photo faces is the pier, so the photographer moves along with it
    assert (camera["lat"], camera["lon"], camera["at"]) == (34.0103, -118.4988, {"lat": 34.0083, "lon": -118.4988})
    assert pier_at("40.7", "-74.0")["lat"] == 34.01  # something else with that name


def test_when_claude_cannot_tell(site, claude):  # noqa: F811
    claude.said = {**PIER, "found": False, "name": "", "address": "", "lat": 0, "lon": 0, "summary": "A room without a window."}
    assert claude.ask(site.first)["answer"] == {"summary": "A room without a window.", "certainty": "sure", "within_km": .2, "place": None, "camera": None}
    claude.said = {**PIER, "lat": 340}
    assert claude.ask(site.first)["answer"]["place"] is None


def test_which_way_a_photo_faces():
    pin, said = {"lat": 34.01, "lon": -118.5}, PIER["camera"]

    def camera(**changed):
        return locate.camera_of({**said, **changed}, pin, pin)
    assert camera() == {"certainty": "likely", "lat": 34.012, "lon": -118.5, "heading": 175, "pitch": 5, "width": 50, "facing": "the arched sign", "at": pin}
    assert camera(heading=-90)["heading"] == 270 and camera(heading=90)["certainty"] == "guess"  # the sign is not in the east
    assert camera(facing_lat=0, facing_lon=0)["at"] is None and camera(width=0)["width"] == 50 and camera(width=170, pitch=-89)["width"] == 100
    assert camera(certainty="none") is None and camera(lat=0, lon=0) is None and camera(lat=95) is None
    assert round(locate.bearing(0, 179.9, 0, -179.9)) == 90 and round(locate.bearing(50, 10, 49, 10)) == 180


@pytest.mark.parametrize("fails, stop, said, words", [
    ((401, "invalid x-api-key"), "", PIER, "ANTHROPIC_API_KEY"), ((400, "Your credit balance is too low"), "", PIER, "credit balance is too low"),
    ((404, "model: nope"), "", PIER, "model: nope"), (None, "refusal", None, "declined"), (None, "max_tokens", PIER, "no usable answer"),
    (None, "end_turn", None, "no usable answer")])
def test_why_there_is_no_answer(site, claude, fails, stop, said, words):  # noqa: F811
    before = claude.ask(site.first)["answer"]
    claude.fails, claude.stop, claude.said = fails, stop, said
    state = claude.ask(site.first)
    assert words in state["problem"] and state["answer"] == before  # the earlier answer stays
    claude.fails, claude.stop, claude.said = None, "end_turn", PIER
    assert claude.ask(site.first)["problem"] is None


def test_asking_twice_at_once_costs_once(site, claude):  # noqa: F811
    claude.go.clear()
    path = f"/api/photos/{site.first}/find-location"
    assert site.owner.post(path, json={}).json()["running"] and site.owner.post(path, json={}).json()["running"]
    claude.go.set()
    claude_state = site.owner.get(path).json()
    while claude_state["running"]:
        time.sleep(.02)
        claude_state = site.owner.get(path).json()
    assert len(claude.asked) == 1


def test_only_the_owner_can_ask_and_only_with_a_key(site, claude):  # noqa: F811
    path = f"/api/photos/{site.first}/find-location"
    assert site.carol.post(path, json={}).status_code == site.carol.get(path).status_code == 403
    assert site.client(None).post(path, json={}).status_code == 401
    assert site.owner.get("/api/library").json()["claude"] is True and "claude" not in site.carol.get("/api/library").json()
    assert site.owner.post("/api/photos/999/find-location", json={}).status_code == 404
    site.app.state.claude.key = ""
    assert "not connected" in site.owner.post(path, json={}).json()["detail"] and not claude.asked
    assert site.owner.get("/api/library").json()["claude"] is False
