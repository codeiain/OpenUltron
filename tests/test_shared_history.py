"""The Mac app's conversation goes into the shared history the HUD shows."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server import ultron_brain as b


def _client(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "_history_file", lambda: tmp_path / "history.jsonl")
    app = FastAPI()
    app.include_router(b.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_desktop_turns_keep_their_origin(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    entries = [
        {"id": "desktop-1", "ts": 1.0, "role": "user", "text": "hi", "from": "desktop"},
        {
            "id": "desktop-2",
            "ts": 1.1,
            "role": "ultron",
            "text": "Hello.",
            "from": "desktop",
        },
        {"id": "x-3", "ts": 1.2, "role": "user", "text": "odd", "from": "somewhere"},
    ]
    assert c.post("/v1/ultron/history", json={"entries": entries}).json() == {
        "added": 3
    }
    got = c.get("/v1/ultron/history").json()["entries"]
    assert [e["from"] for e in got] == ["desktop", "desktop", "pc"]
    # a retried upload isn't stored twice
    assert c.post("/v1/ultron/history", json={"entries": entries}).json() == {
        "added": 0
    }
