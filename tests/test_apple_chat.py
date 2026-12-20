"""ULTRON_CHAT_MODEL=apple: plain chat is answered by Apple's on-device model;
anything needing tools or live data goes to the main brain (Claude)."""

import pytest

from ultron.server import apple_chat, assistant_tools
from ultron.server import ultron_brain as b

# -- apple_chat.stream ----------------------------------------------------------------


def _fake_snapshots(monkeypatch, snaps, error=None):
    seen = {}

    def snapshots(instructions, prompt):
        seen.update(instructions=instructions, prompt=prompt)
        yield from snaps
        if error:
            raise error

    monkeypatch.setattr(apple_chat, "_snapshots", snapshots)
    return seen


def _drain(gen):
    out = []
    try:
        while True:
            out.append(next(gen))
    except StopIteration as stop:
        return out, stop.value


def test_stream_yields_new_text_from_snapshots(monkeypatch):
    seen = _fake_snapshots(
        monkeypatch,
        [
            "Octopuses have",
            "Octopuses have three hearts",
            "Octopuses have three hearts, sir.",
        ],
    )
    out, full = _drain(
        apple_chat.stream("You are Ultron.", [{"role": "user", "content": "fun fact?"}])
    )
    assert "".join(out) == "Octopuses have three hearts, sir."
    assert full == "Octopuses have three hearts, sir."
    assert seen["instructions"].startswith("You are Ultron.")
    assert "HANDOFF" in seen["instructions"]
    assert "fun fact?" in seen["prompt"]


@pytest.mark.parametrize("reply", ["HANDOFF", " handoff.", "HAND", "HANDOFF: weather"])
def test_handoff_is_never_spoken(monkeypatch, reply):
    _fake_snapshots(monkeypatch, ["HAN", reply])
    with pytest.raises(apple_chat.Handoff):
        _drain(apple_chat.stream("sys", [{"role": "user", "content": "x"}]))


def test_error_before_text_raises(monkeypatch):
    _fake_snapshots(monkeypatch, [], error=RuntimeError("model busy"))
    with pytest.raises(apple_chat.AppleChatError):
        _drain(apple_chat.stream("sys", [{"role": "user", "content": "x"}]))


def test_prompt_keeps_recent_turns_only(monkeypatch):
    seen = _fake_snapshots(monkeypatch, ["Hi."])
    turns = [{"role": "user", "content": f"msg {i}"} for i in range(20)]
    _drain(apple_chat.stream("sys", turns))
    assert "msg 19" in seen["prompt"] and "msg 5" not in seen["prompt"]


def test_enabled_reads_env_or_keys_file(monkeypatch):
    from ultron.server import cloud_router

    monkeypatch.setattr(apple_chat.sys, "platform", "darwin")
    monkeypatch.delenv("ULTRON_CHAT_MODEL", raising=False)
    monkeypatch.setattr(
        cloud_router, "_load_keys", lambda: {"ULTRON_CHAT_MODEL": "Apple"}
    )
    assert apple_chat.enabled()
    monkeypatch.setenv("ULTRON_CHAT_MODEL", "")
    assert not apple_chat.enabled()


# -- routing in the brain -------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "any new emails?",
        "what's on my calendar tomorrow",
        "remind me to call Mom",
        "what's the weather in Leeds",
        "search for flights to Delhi",
        "who won the match last night",
        "open Safari",
        "add milk to my shopping list",
        "what's 17 times 23",
        "what is 15% of 80",
        "calculate the square root of 2",
    ],
)
def test_tool_questions_skip_apple(said):
    assert not b._chat_only(said)


@pytest.mark.parametrize(
    "said", ["tell me a joke", "explain black holes simply", "how are you, Ultron?"]
)
def test_chat_goes_to_apple(said):
    assert b._chat_only(said)


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(b, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(b, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    monkeypatch.setattr(apple_chat, "enabled", lambda: True)
    b._DRAFTS.clear()
    b._FINAL.clear()
    calls = {"claude": 0}

    def claude(*a, **k):
        calls["claude"] += 1
        yield "Claude here."
        return {"content": "Claude here."}

    monkeypatch.setattr(b, "_chat_stream", claude)
    return calls


def _text(items):
    return "".join(i for i in items if isinstance(i, str))


def test_chat_answered_on_device(brain, monkeypatch):
    def apple(system, turns):
        yield "Why did the robot "
        yield "cross the road?"
        return "Why did the robot cross the road?"

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(b.reply_events("t", [{"role": "user", "content": "tell me a joke"}]))
    assert _text(out) == "Why did the robot cross the road?"
    assert brain["claude"] == 0
    assert b._BRAIN["model"] == "apple/on-device"


def test_handoff_goes_to_claude(brain, monkeypatch):
    def apple(system, turns):
        raise apple_chat.Handoff()
        yield  # pragma: no cover

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(b.reply_events("t", [{"role": "user", "content": "tell me a joke"}]))
    assert _text(out) == "Claude here." and brain["claude"] == 1


def test_apple_failure_goes_to_claude(brain, monkeypatch):
    def apple(system, turns):
        raise apple_chat.AppleChatError("unavailable")
        yield  # pragma: no cover

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(b.reply_events("t", [{"role": "user", "content": "tell me a joke"}]))
    assert _text(out) == "Claude here."


def test_tool_question_never_tries_apple(brain, monkeypatch):
    monkeypatch.setattr(apple_chat, "stream", lambda *a: pytest.fail("used Apple"))
    out = list(b.reply_events("t", [{"role": "user", "content": "any new emails?"}]))
    assert _text(out) == "Claude here."


def test_mix_off_uses_claude(brain, monkeypatch):
    monkeypatch.setattr(apple_chat, "enabled", lambda: False)
    monkeypatch.setattr(apple_chat, "stream", lambda *a: pytest.fail("used Apple"))
    out = list(b.reply_events("t", [{"role": "user", "content": "tell me a joke"}]))
    assert _text(out) == "Claude here."


def test_failed_prefetch_still_goes_to_apple(brain, monkeypatch):
    monkeypatch.setattr(b, "_prefetch", lambda *a, **k: "Tool failed: search is down")

    def apple(system, turns):
        yield "Here's one."
        return "Here's one."

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(b.reply_events("t", [{"role": "user", "content": "tell me a joke"}]))
    assert _text(out) == "Here's one." and brain["claude"] == 0


# -- Apple writes the answer after a tool runs (saves Claude's second call) -----------


def _tool_round_claude(calls_made, tool="get_weather", args='{"location": "Leeds"}'):
    def claude(convo, *a, **k):
        calls_made.append(convo)
        if len(calls_made) == 1:
            call = {
                "id": "c1",
                "type": "function",
                "function": {"name": tool, "arguments": args},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover
        yield "Claude's answer."
        return {"content": "Claude's answer."}

    return claude


def test_apple_writes_the_answer_after_a_tool(brain, monkeypatch):
    calls = []
    seen = {}
    monkeypatch.setattr(b, "_chat_stream", _tool_round_claude(calls))
    monkeypatch.setattr(
        b, "_run_tool", lambda conv, name, args, said="": "Leeds: 6C, rain"
    )

    def apple(system, turns, rules=None):
        seen.update(system=system, turns=turns, rules=rules)
        yield "It's 6 degrees and raining in Leeds, sir."
        return "It's 6 degrees and raining in Leeds, sir."

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(
        b.reply_events(
            "t", [{"role": "user", "content": "what's the weather in Leeds"}]
        )
    )
    assert _text(out) == "It's 6 degrees and raining in Leeds, sir."
    assert len(calls) == 1  # Claude only picked the tool
    assert "Leeds: 6C, rain" in seen["turns"][-1]["content"]
    assert "tool results" in seen["rules"].lower()
    assert b._BRAIN["model"] == "apple/on-device"


def test_claude_answers_when_apple_hands_off_after_a_tool(brain, monkeypatch):
    calls = []
    monkeypatch.setattr(b, "_chat_stream", _tool_round_claude(calls))
    monkeypatch.setattr(
        b, "_run_tool", lambda conv, name, args, said="": "Leeds: 6C, rain"
    )

    def apple(system, turns, rules=None):
        raise apple_chat.Handoff("HANDOFF")
        yield  # pragma: no cover

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(
        b.reply_events(
            "t", [{"role": "user", "content": "what's the weather in Leeds"}]
        )
    )
    assert _text(out) == "Claude's answer." and len(calls) == 2


def test_screen_and_browser_steps_stay_with_claude(brain, monkeypatch):
    calls = []
    monkeypatch.setattr(
        b, "_chat_stream", _tool_round_claude(calls, "desktop_click", '{"id": 3}')
    )
    monkeypatch.setattr(b, "_run_tool", lambda conv, name, args, said="": "clicked")
    monkeypatch.setattr(apple_chat, "stream", lambda *a, **k: pytest.fail("Apple"))
    list(
        b.reply_events(
            "t", [{"role": "user", "content": "what's the weather in Leeds"}]
        )
    )
    assert len(calls) == 2


def test_handoff_anywhere_in_the_after_tool_answer(brain, monkeypatch):
    """Apple said "I cannot access the note. HANDOFF." and it was spoken: the whole
    short answer is checked before anything is said."""
    calls = []
    monkeypatch.setattr(b, "_chat_stream", _tool_round_claude(calls))
    monkeypatch.setattr(b, "_run_tool", lambda conv, name, args, said="": "Tool failed")

    def apple(system, turns, rules=None):
        yield "I cannot access the Shopping note. HANDOFF."
        return "I cannot access the Shopping note. HANDOFF."

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(
        b.reply_events("t", [{"role": "user", "content": "read my shopping note"}])
    )
    assert _text(out) == "Claude's answer." and len(calls) == 2


def test_after_tool_prompt_has_no_creator_line(brain, monkeypatch):
    """The creator line made every after-tool answer start "You created me, sir."."""
    calls, seen = [], {}
    monkeypatch.setattr(b, "_chat_stream", _tool_round_claude(calls))
    monkeypatch.setattr(b, "_run_tool", lambda conv, name, args, said="": "Leeds: 6C")

    def apple(system, turns, rules=None):
        seen["system"] = system
        yield "Six degrees, sir."
        return "Six degrees, sir."

    monkeypatch.setattr(apple_chat, "stream", apple)
    out = list(b.reply_events("t", [{"role": "user", "content": "weather in Leeds"}]))
    assert _text(out) == "Six degrees, sir."
    assert "created" not in seen["system"].lower()
    assert "own words" in apple_chat.FINISH_RULES


# -- status questions, follow-ups, and saying only what was asked ----------------------


@pytest.mark.parametrize(
    "said",
    [
        "what are you working on",
        "show me",
        "do it",
        "open that",
        "what's the status",
        "read me the plan",
    ],
)
def test_status_and_follow_ups_go_to_claude(said):
    """Apple answered "show me" with "Stopped, sir." (it can't act or see the plan)."""
    assert not b._chat_only(said)


@pytest.mark.parametrize(
    "said", ["tell me a joke", "explain black holes", "how are you"]
)
def test_plain_chat_still_goes_to_apple(said):
    assert b._chat_only(said)


@pytest.mark.parametrize(
    ("said", "creator", "setup"),
    [
        ("tell me a joke", False, False),
        ("who made you?", True, False),
        ("what AI do you run on?", False, True),
    ],
)
def test_apple_hears_creator_and_setup_only_when_asked(
    brain, monkeypatch, said, creator, setup
):
    seen = {}

    def apple(system, turns, rules=None):
        seen["system"] = system
        yield "OK."
        return "OK."

    monkeypatch.setattr(apple_chat, "stream", apple)
    list(b.reply_events("t", [{"role": "user", "content": said}]))
    assert ("your creator" in seen["system"]) is creator
    assert ("Your setup" in seen["system"]) is setup


def test_apple_skips_the_huds_example_exchange():
    prompt = apple_chat._prompt(
        [
            {"role": "user", "content": "Who are you, and are you made by NVIDIA?"},
            {
                "role": "assistant",
                "content": "I am Ultron, sir, an AI. You created me.",
            },
            {"role": "user", "content": "tell me a joke"},
        ]
    )
    assert "NVIDIA" not in prompt and "You created me" not in prompt
    assert "tell me a joke" in prompt
