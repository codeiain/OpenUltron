"""ULTRON_PROVIDER=claude-code: the brain answers through the local `claude` CLI."""

import json
import stat
import sys
import textwrap
import time

import pytest

from ultron.server import claude_code as cc

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Weather for a place.",
            "parameters": {
                "type": "object",
                "properties": {"location": {"type": "string"}},
                "required": ["location"],
            },
        },
    }
]


def _fake_cli(tmp_path, monkeypatch, body: str):
    """A stand-in `claude` running *body* (Python), found via ULTRON_CLAUDE_BIN."""
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("ULTRON_CLAUDE_BIN", str(script))
    return script


IMAGE = "data:image/png;base64,AAAA"


def _result(text: str, error: bool = False) -> str:
    """A stream-json result line, quoted for pasting into a fake CLI script."""
    line = json.dumps({"type": "result", "is_error": error, "result": text})
    return json.dumps(line)


def _delta(text: str) -> str:
    return json.dumps(
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": text},
            },
        }
    )


def test_command_flags(monkeypatch):
    monkeypatch.delenv("ULTRON_CLAUDE_BIN", raising=False)
    cmd = cc.command("haiku", "SYS")
    assert cmd[0] == "claude"
    for flag in (
        "-p",
        "--verbose",
        "--include-partial-messages",
        "--no-session-persistence",
        "--strict-mcp-config",
    ):
        assert flag in cmd
    assert cmd[cmd.index("--output-format") + 1] == "stream-json"
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "haiku"
    assert cmd[cmd.index("--system-prompt") + 1] == "SYS"


def test_build_prompt_lists_tools_and_format():
    system, transcript = cc.build_prompt(
        [
            {"role": "system", "content": "You are Ultron."},
            {"role": "user", "content": "hi"},
        ],
        TOOLS,
    )
    # the fixed tool list comes first, so it stays cached when the time etc. change
    assert system.index("get_weather") < system.index("You are Ultron.")
    assert "get_weather" in system and '"location"' in system
    assert "<function=" in system and "<parameter=" in system
    assert "hi" in transcript and "You are Ultron." not in transcript


def test_transcript_includes_tool_round():
    _, transcript = cc.build_prompt(
        [
            {"role": "user", "content": "weather in Leeds?"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "get_weather",
                            "arguments": '{"location": "Leeds"}',
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": '{"temp": 7}'},
        ],
        TOOLS,
    )
    assert "<function=get_weather>" in transcript
    assert "<parameter=location>Leeds</parameter>" in transcript
    assert '{"temp": 7}' in transcript
    assert transcript.index("Leeds?") < transcript.index('{"temp": 7}')


def test_list_content_text_only():
    _, transcript = cc.build_prompt(
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "what is this"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,AAAA"},
                    },
                ],
            }
        ],
        [],
    )
    assert "what is this" in transcript and "base64" not in transcript


def test_stream_yields_deltas_and_returns_message(tmp_path, monkeypatch):
    _fake_cli(
        tmp_path,
        monkeypatch,
        f"""
        import sys
        sys.stdin.read()
        print({json.dumps(json.dumps({"type": "system", "subtype": "init"}))})
        print({_delta("Hello ")!r})
        print({_delta("there.")!r})
        print({_result("Hello there.")})
        """,
    )
    gen = cc.stream([{"role": "user", "content": "hi"}], TOOLS, "haiku")
    out = []
    try:
        while True:
            out.append(next(gen))
    except StopIteration as stop:
        msg = stop.value
    assert out == ["Hello ", "there."]
    assert msg == {"role": "assistant", "content": "Hello there.", "tool_calls": None}


def test_missing_cli_raises(monkeypatch):
    monkeypatch.setenv("ULTRON_CLAUDE_BIN", "/nonexistent/claude")
    with pytest.raises(cc.ClaudeCodeError):
        list(cc.stream([{"role": "user", "content": "hi"}], [], "haiku"))


def test_error_result_raises(tmp_path, monkeypatch):
    _fake_cli(
        tmp_path,
        monkeypatch,
        f"""
        import sys
        sys.stdin.read()
        print({_result("OAuth session expired", error=True)})
        sys.exit(1)
        """,
    )
    with pytest.raises(cc.ClaudeCodeError, match="OAuth"):
        list(cc.stream([{"role": "user", "content": "hi"}], [], "haiku"))


def test_timeout_kills(tmp_path, monkeypatch):
    _fake_cli(tmp_path, monkeypatch, "import time\ntime.sleep(30)\n")
    t = time.time()
    with pytest.raises(cc.ClaudeCodeError, match="timed out"):
        list(cc.stream([{"role": "user", "content": "hi"}], [], "haiku", timeout=1))
    assert time.time() - t < 10


def test_api_key_not_passed(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    _fake_cli(
        tmp_path,
        monkeypatch,
        """
        import os, sys, json
        sys.stdin.read()
        env = os.environ
        leak = env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_BASE_URL")
        txt = "leaked" if leak else "clean"
        print(json.dumps({"type": "result", "is_error": False, "result": txt}))
        """,
    )
    gen = cc.stream([{"role": "user", "content": "hi"}], [], "haiku")
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        assert stop.value["content"] == "clean"


def test_later_notes_stay_in_place():
    """A note added mid-conversation ("the user's request now: use your tools") was
    hoisted into the system prompt, so after every tool round Claude read it again
    and repeated the action. Only the leading system messages are the system prompt."""
    system, transcript = cc.build_prompt(
        [
            {"role": "system", "content": "You are Ultron."},
            {"role": "user", "content": "stop the other task"},
            {
                "role": "system",
                "content": "The user's request now: stop. Use your tools now.",
            },
            {
                "role": "assistant",
                "content": "Stopping it, sir.",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "self_dev",
                            "arguments": '{"action": "stop"}',
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "Stopped."},
        ],
        [],
    )
    assert "request now" not in system
    order = [
        transcript.index(s)
        for s in ("stop the other task", "request now", "Stopping it, sir.", "Stopped.")
    ]
    assert order == sorted(order)
    assert "[Tool result: self_dev]" in transcript
