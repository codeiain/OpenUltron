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


def test_updates_go_to_an_open_hud():
    """Self-dev plans and reminders showed in the orb's bubble while the user chatted
    in the HUD: while a HUD is open they go to its chat instead."""
    from ultron.server import assistant_tools

    c = _client()
    assistant_tools.pop_events()  # start empty
    assistant_tools._HUD_OPEN["at"] = 0.0
    c.get("/v1/ultron/events?client=hud")  # a HUD is open (it checks in every 4 s)
    assistant_tools.push_event("selfdev", "Here's my plan.")
    assert c.get("/v1/ultron/events?client=desktop").json()["events"] == []
    got = c.get("/v1/ultron/events?client=hud").json()["events"]
    assert [e["text"] for e in got] == ["Here's my plan."]
    # no HUD for a while: the Mac app takes updates again
    assistant_tools.push_event("selfdev", "Done.")
    assistant_tools._HUD_OPEN["at"] = 0.0
    got = c.get("/v1/ultron/events?client=desktop").json()["events"]
    assert [e["text"] for e in got] == ["Done."]
