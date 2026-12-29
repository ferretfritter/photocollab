"""How many files there are, and how much room they take."""
from photocollab import storage

from .test_app import site  # noqa: F401


def shown(client, **options):
    return client.get("/api/library", params=options).json().get("storage")


def test_every_file_is_counted_once(site):
    state, data = site.app.state, site.data
    assert shown(site.owner) == {"found": None, "error": None} and shown(site.carol) is None
    state.pictures.look()
    (data / "import").mkdir(exist_ok=True)
    (data / "import/new.JPG").write_bytes(b"1234")
    (data / "notes.txt").write_bytes(b"123")
    (site.library / ".incoming.jpg").write_bytes(b"12")
    (site.library / "old.jpeg").write_bytes(b"1")
    state.storage.look()
    found = shown(site.owner)["found"]
    kinds = {one["kind"]: one for one in found["kinds"]}
    assert kinds["photos"]["files"] == len(site.ids) + 1 and kinds["thumb"]["files"] == kinds["medium"]["files"] == len(site.ids)
    assert {one["type"]: one["files"] for one in found["types"]} == {"JPG": 5, "PNG": 1}
    assert (kinds["import"]["files"], kinds["import"]["bytes"]) == (1, 4)
    assert (kinds["other"]["files"], kinds["other"]["bytes"]) == (2, 5)
    assert kinds["database"]["bytes"] >= (data / "photocollab.db").stat().st_size
    files = [path for path in data.rglob("*") if path.is_file()]
    assert found["files"] == len(files) and found["free"] > 0


def test_it_is_only_measured_again_while_someone_looks(site, monkeypatch):
    sizes = site.app.state.storage
    sizes.look()
    first = sizes.found
    (site.library / "more.jpg").write_bytes(b"1")
    monkeypatch.setattr(storage, "AGAIN", 0)
    shown(site.owner)
    sizes.look()
    assert sizes.found is first
    shown(site.owner, details=True)
    assert sizes.hurry.is_set()
    sizes.look()
    assert sizes.found["files"] == first["files"] + 1
