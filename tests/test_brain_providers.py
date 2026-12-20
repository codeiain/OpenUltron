"""ULTRON_PROVIDER sends the voice brain straight to a provider instead of OmniRoute."""

import json

from ultron.server import ultron_brain as b


def test_default_is_omniroute(monkeypatch):
    monkeypatch.delenv("ULTRON_PROVIDER", raising=False)
    url, headers, model = b._endpoint(b.CLOUD_MODEL)
    assert url == f"{b.OMNIROUTE}/v1/chat/completions"
    assert headers == {} and model == b.CLOUD_MODEL


def test_each_provider_gets_its_url_key_and_model(monkeypatch):
    for name, (base, key_name, default) in b.PROVIDERS.items():
        if name == "custom":
            continue
        monkeypatch.setenv("ULTRON_PROVIDER", name.upper())
        monkeypatch.setenv(key_name, "test-key")
        url, headers, model = b._endpoint(b.CLOUD_MODEL)
        assert url == f"{base}/chat/completions"
        assert headers == {"Authorization": "Bearer test-key"}
        assert model == default
        assert b._endpoint("my-model")[2] == "my-model"  # ULTRON_BRAIN_MODEL wins


def test_custom_provider_uses_its_base(monkeypatch):
    monkeypatch.setenv("ULTRON_PROVIDER", "custom")
    monkeypatch.setenv("ULTRON_API_BASE", "https://llm.example/v1/")
    monkeypatch.setenv("ULTRON_API_KEY", "k")
    assert b._endpoint("m")[0] == "https://llm.example/v1/chat/completions"


def _drain(gen):
    out = []
    try:
        while True:
            out.append(next(gen))
    except StopIteration as stop:
        return out, stop.value


def test_claude_code_stream_routes_to_cli(monkeypatch):
    from ultron.server import claude_code

    seen = {}

    def fake_stream(messages, tools, model):
        seen.update(messages=messages, tools=tools, model=model)
        yield "Hi "
        yield "there."
        return {"role": "assistant", "content": "Hi there.", "tool_calls": None}

    monkeypatch.setenv("ULTRON_PROVIDER", "Claude-Code")
    monkeypatch.setattr(claude_code, "stream", fake_stream)
    out, msg = _drain(
        b._chat_stream([{"role": "user", "content": "hi"}], True, b.CLOUD_MODEL)
    )
    assert out == ["Hi ", "there."] and msg["content"] == "Hi there."
    assert seen["model"] == claude_code.DEFAULT_MODEL
    assert {t["function"]["name"] for t in seen["tools"]} == {
        t["function"]["name"] for t in b._tools(True)
    }
    _drain(b._chat_stream([{"role": "user", "content": "hi"}], True, "sonnet"))
    assert seen["model"] == "sonnet"  # ULTRON_BRAIN_MODEL wins


def test_claude_code_failure_falls_back_to_local(monkeypatch):
    from ultron.server import claude_code

    def broken(messages, tools, model):
        raise claude_code.ClaudeCodeError("signed out")
        yield  # pragma: no cover

    monkeypatch.setenv("ULTRON_PROVIDER", "claude-code")
    monkeypatch.setattr(claude_code, "stream", broken)
    monkeypatch.setattr(
        b, "_local", lambda m: {"role": "assistant", "content": "local"}
    )
    out, msg = _drain(b._chat_stream([{"role": "user", "content": "hi"}]))
    assert out == ["local"] and msg["content"] == "local"
    assert (
        b._chat([{"role": "user", "content": "hi"}], tools=False)["content"] == "local"
    )


def test_claude_code_non_streamed_chat(monkeypatch):
    from ultron.server import claude_code

    def fake_stream(messages, tools, model):
        assert tools == []
        yield "Done."
        return {"role": "assistant", "content": "Done.", "tool_calls": None}

    monkeypatch.setenv("ULTRON_PROVIDER", "claude-code")
    monkeypatch.setattr(claude_code, "stream", fake_stream)
    assert (
        b._chat([{"role": "user", "content": "x"}], tools=False)["content"] == "Done."
    )


def test_provider_read_from_keys_file(monkeypatch):
    """`ultron gui` (macOS/Linux) doesn't load cloud-keys.env into the environment."""
    from ultron.server import cloud_router

    monkeypatch.delenv("ULTRON_PROVIDER", raising=False)
    monkeypatch.setattr(
        cloud_router, "_load_keys", lambda: {"ULTRON_PROVIDER": "Claude-Code"}
    )
    assert b._provider() == "claude-code"
    monkeypatch.setenv("ULTRON_PROVIDER", "gemini")  # the environment wins
    assert b._provider() == "gemini"


def test_garbled_text_call_is_dropped():
    """Claude once wrote a call inside a call; the outer one took the markup as its
    title and made a junk note. A call with tool markup in a value is dropped."""
    content = (
        "<tool_call><function=make_note><parameter=title><tool_call>"
        "<function=make_note><parameter=title>Ultron test note</parameter>"
        "<parameter=text>hi</parameter></function></tool_call>"
        "<tool_call><function=make_note><parameter=title>Ultron test note"
        "</parameter><parameter=text>hi</parameter></function></tool_call>"
    )
    calls = b._text_tool_calls(content)
    titles = [json.loads(c["function"]["arguments"])["title"] for c in calls]
    assert titles == ["Ultron test note"]


def test_brain_note_tells_the_truth(monkeypatch):
    """Asked about its setup, Ultron said 'free cloud models through OmniRoute'
    while running on Claude Code: it's told its real setup now."""
    from ultron.server import apple_chat

    monkeypatch.setenv("ULTRON_PROVIDER", "claude-code")
    monkeypatch.setattr(apple_chat, "enabled", lambda: True)
    note = b._brain_note()
    assert "Claude Code" in note and "Apple" in note and "OmniRoute" not in note
    monkeypatch.setattr(apple_chat, "enabled", lambda: False)
    monkeypatch.setenv("ULTRON_PROVIDER", "")
    assert "OmniRoute" in b._brain_note() and "Apple" not in b._brain_note()


def test_ultron_knows_the_user_is_its_creator(monkeypatch):
    """Every brain is told the person talking is its creator (no name: that stays
    on this Mac)."""
    from ultron.server import apple_chat, assistant_tools

    seen = {}

    def claude(convo, *a, **k):
        seen["main"] = " ".join(
            str(m.get("content")) for m in convo if m.get("role") == "system"
        )
        yield "Yes, sir."
        return {"content": "Yes, sir."}

    def apple(system, turns):
        seen["apple"] = system
        yield "You created me, sir."
        return "You created me, sir."

    monkeypatch.setattr(b, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(b, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda *a: [])
    monkeypatch.setattr(b, "_chat_stream", claude)
    monkeypatch.setattr(apple_chat, "stream", apple)
    monkeypatch.setattr(apple_chat, "enabled", lambda: False)
    list(b.reply_events("t", [{"role": "user", "content": "who made you?"}]))
    list(b.reply_events("t2", [{"role": "user", "content": "open notes"}]))
    # who made it goes to Claude now (Apple's model sorts it as needing Claude)
    assert "talking to you is your creator" in seen["main"]


def test_words_spoken_before_a_tool_are_kept(monkeypatch):
    """Text said before a text tool call was dropped from the conversation, so the
    model said it all again after the tool ran."""
    from ultron.server import apple_chat, assistant_tools

    rounds = []

    def claude(convo, *a, **k):
        rounds.append([dict(m) for m in convo])
        if len(rounds) == 1:
            text = (
                "Stopping it now, sir. <tool_call><function=self_dev>"
                "<parameter=action>status</parameter></function></tool_call>"
            )
            yield "Stopping it now, sir. "
            return {"content": text}
        yield "Done."
        return {"content": "Done."}

    monkeypatch.setattr(b, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(b, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda *a: [])
    monkeypatch.setattr(apple_chat, "enabled", lambda: False)
    monkeypatch.setattr(b, "_chat_stream", claude)
    monkeypatch.setattr(
        b, "_run_tool", lambda conv, name, args, said="": "Nothing running."
    )
    list(b.reply_events("t", [{"role": "user", "content": "stop the other task"}]))
    said = [m for m in rounds[1] if m.get("role") == "assistant"][-1]
    assert said["content"] == "Stopping it now, sir."
    assert said["tool_calls"][0]["function"]["name"] == "self_dev"


def test_mac_gets_no_windows_only_tools(monkeypatch):
    """Every Claude call carries the tool list: Windows-only tools and the opt-in
    bug-bounty tools were ~1,500 tokens of dead weight per question on a Mac."""
    monkeypatch.setattr(b.sys, "platform", "darwin")
    monkeypatch.delenv("ULTRON_BUGBOUNTY", raising=False)
    names = {t["function"]["name"] for t in b._tools(False)}
    assert not names & {
        "app_usage",
        "clean_temp_files",
        "startup_apps",
        "set_startup_app",
        "lock_pc",
        "power",
        "set_brightness",
        "media_control",
        "read_screen",
        "bugbounty_scope",
        "bugbounty_recon",
    }
    assert {"get_weather", "search_brain", "set_reminder", "check_email"} <= names
    assert "bugbounty" not in b._guard_prompt()
    monkeypatch.setenv("ULTRON_BUGBOUNTY", "1")
    assert "bugbounty_scope" in {t["function"]["name"] for t in b._tools(False)}


def _scripted(rounds_out):
    """A fake Claude: each round is (spoken text, tool call or None)."""
    state = {"n": 0}

    def claude(convo, *a, **k):
        text, call = rounds_out[min(state["n"], len(rounds_out) - 1)]
        state["n"] += 1
        if text:
            yield text
        calls = None
        if call:
            calls = [{"id": f"c{state['n']}", "type": "function", "function": call}]
        return {"content": text, "tool_calls": calls}

    return claude


def _quiet_brain(monkeypatch):
    from ultron.server import apple_chat, assistant_tools

    monkeypatch.setattr(b, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(b, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda *a: [])
    monkeypatch.setattr(apple_chat, "enabled", lambda: False)


def test_same_tool_call_runs_once_per_reply(monkeypatch):
    """Claude checked the self-dev status twice in one reply and spoke both times."""
    _quiet_brain(monkeypatch)
    status = {"name": "self_dev", "arguments": '{"action": "status"}'}
    monkeypatch.setattr(
        b,
        "_chat_stream",
        _scripted([("", status), ("", status), ("Still being coded, sir.", None)]),
    )
    ran = []
    monkeypatch.setattr(
        b, "_run_tool", lambda conv, name, args, said="": ran.append(name) or "coding"
    )
    out = "".join(
        i
        for i in b.reply_events("t", [{"role": "user", "content": "eta?"}])
        if isinstance(i, str)
    )
    assert ran == ["self_dev"]
    assert out.strip() == "Still being coded, sir."


def test_a_repeated_answer_is_not_said_twice(monkeypatch):
    _quiet_brain(monkeypatch)
    status = {"name": "self_dev", "arguments": '{"action": "status"}'}
    monkeypatch.setattr(
        b,
        "_chat_stream",
        _scripted(
            [
                (
                    "The iPhone app is still being coded, sir. I'll tell you then.",
                    status,
                ),
                ("The iPhone app is still being coded, sir, no estimate yet.", None),
            ]
        ),
    )
    monkeypatch.setattr(b, "_run_tool", lambda conv, name, args, said="": "coding")
    out = "".join(
        i
        for i in b.reply_events("t", [{"role": "user", "content": "eta?"}])
        if isinstance(i, str)
    )
    assert out.count("still being coded") == 1


def test_new_information_after_a_tool_is_still_said(monkeypatch):
    _quiet_brain(monkeypatch)
    cal = {"name": "calendar_events", "arguments": '{"day": "tomorrow"}'}
    monkeypatch.setattr(
        b,
        "_chat_stream",
        _scripted(
            [
                ("Checking your calendar, sir.", cal),
                ("You have a dentist appointment at 3pm.", None),
            ]
        ),
    )
    monkeypatch.setattr(b, "_run_tool", lambda conv, name, args, said="": "Dentist 3pm")
    out = "".join(
        i
        for i in b.reply_events("t", [{"role": "user", "content": "tomorrow?"}])
        if isinstance(i, str)
    )
    assert "Checking your calendar" in out and "dentist appointment at 3pm" in out
