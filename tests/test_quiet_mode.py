"""Quiet mode: the Mac app turns Ultron's voice off; the HUD reads it from events."""


def _client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ultron.server.ultron_brain import ultron_router

    app = FastAPI()
    app.include_router(ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_quiet_flag_round_trip():
    c = _client()
    assert c.post("/v1/ultron/quiet?on=true").json() == {"on": True}
    assert c.get("/v1/ultron/events?client=hud").json()["quiet"] is True
    assert c.post("/v1/ultron/quiet?on=false").json() == {"on": False}
    assert c.get("/v1/ultron/events?client=desktop").json()["quiet"] is False


def test_quiet_refuses_foreign_origin():
    r = _client().post(
        "/v1/ultron/quiet?on=true", headers={"origin": "https://evil.example"}
    )
    assert r.status_code == 403
