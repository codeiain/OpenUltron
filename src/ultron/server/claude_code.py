"""The voice brain through the local Claude Code CLI (ULTRON_PROVIDER=claude-code).

Runs ``claude -p`` with Claude Code's own tools, settings, plugins and MCP servers
switched off, so it only thinks; Ultron's tools stay Ultron's. They are described in
the system prompt and Claude writes a call as text
(``<function=name><parameter=k>v</parameter></function>``), which the brain's
``_text_tool_calls`` already reads and its stream already keeps from being spoken.

Uses the CLI's own sign-in (run ``claude`` once and log in). For personal use only.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Generator

logger = logging.getLogger(__name__)

NAME = "claude-code"
DEFAULT_MODEL = "haiku"


class ClaudeCodeError(RuntimeError):
    """The CLI is missing, signed out, failed or timed out."""


_TOOL_RULES = """
# Tools
You can call these tools. To call one, reply with only the call, nothing else:
<tool_call><function=TOOL_NAME><parameter=ARG_NAME>value</parameter></function></tool_call>
Use one <parameter=...> per argument; give objects or lists as JSON. Several calls may
follow each other. You will then get the results and can answer or call again.
When no tool is needed, just answer in plain spoken words.

Available tools (JSON schema):
"""


def _text(content: Any) -> str:
    """Message content as text; image parts are dropped (no vision here)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            p.get("text", "")
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return "" if content is None else str(content)


def _call_text(call: dict[str, Any]) -> str:
    fn = call.get("function") or {}
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except ValueError:
        args = {}
    params = "".join(
        f"<parameter={k}>{v if isinstance(v, str) else json.dumps(v)}</parameter>"
        for k, v in (args.items() if isinstance(args, dict) else [])
    )
    return f"<tool_call><function={fn.get('name', '')}>{params}</function></tool_call>"


def build_prompt(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> tuple[str, str]:
    """(system prompt, transcript) for one ``claude -p`` run. Only the leading system
    messages become the system prompt; a note added later stays where it was, or
    Claude rereads "use your tools now" after every tool round and repeats itself."""
    lead = 0
    while lead < len(messages) and messages[lead].get("role") == "system":
        lead += 1
    system = "\n\n".join(_text(m.get("content")) for m in messages[:lead])
    if tools:
        # The tool list goes first: it's the same on every call, so it stays in
        # Claude's prompt cache while the time, memory and history after it change.
        listing = "\n".join(
            json.dumps(t.get("function", t), separators=(",", ":")) for t in tools
        )
        system = (_TOOL_RULES.strip() + "\n" + listing + "\n\n# You\n" + system).strip()
    lines: list[str] = []
    tool_names: dict[str, str] = {}
    for m in messages[lead:]:
        role = m.get("role")
        text = _text(m.get("content")).strip()
        if role == "system":
            lines.append(f"[Note]\n{text}")
            continue
        if role == "assistant":
            for c in m.get("tool_calls") or []:
                tool_names[c.get("id", "")] = (c.get("function") or {}).get("name", "")
            calls = "".join(_call_text(c) for c in m.get("tool_calls") or [])
            lines.append(f"[Assistant]\n{(text + chr(10) + calls).strip()}")
        elif role == "tool":
            name = tool_names.get(m.get("tool_call_id", ""), "")
            lines.append(f"[Tool result{': ' + name if name else ''}]\n{text}")
        else:
            lines.append(f"[User]\n{text}")
    lines.append("[Assistant]")
    transcript = (
        "This is the conversation so far. Write only the assistant's next reply.\n\n"
        + "\n\n".join(lines)
    )
    return system.strip(), transcript


def command(model: str, system: str) -> list[str]:
    return [
        os.environ.get("ULTRON_CLAUDE_BIN", "claude"),
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--tools",
        "",
        "--no-session-persistence",
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--model",
        model,
        "--system-prompt",
        system,
    ]


def stream(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    model: str = DEFAULT_MODEL,
    timeout: float = 60,
) -> Generator[str, None, dict[str, Any]]:
    """Yield text deltas; return the full assistant message. Raises ClaudeCodeError."""
    system, transcript = build_prompt(messages, tools)
    cmd = command(model, system)
    if not shutil.which(cmd[0]):
        raise ClaudeCodeError(f"Claude Code CLI not found: {cmd[0]}")
    # Your own login only: no API key, and nothing inherited (say, from a parent
    # Claude Code session) pointing it at another endpoint or model.
    drop = {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_SMALL_FAST_MODEL",
    }
    env = {k: v for k, v in os.environ.items() if k not in drop}
    errlog = tempfile.TemporaryFile(mode="w+")  # a pipe could fill and stall the CLI
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errlog,
            text=True,
            cwd=tempfile.gettempdir(),
            env=env,
        )
    except OSError as exc:
        errlog.close()
        raise ClaudeCodeError(f"could not start Claude Code: {exc}") from exc
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    content, final, error = "", None, None
    try:
        assert proc.stdin and proc.stdout
        proc.stdin.write(transcript)
        proc.stdin.close()
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "stream_event":
                delta = (ev.get("event") or {}).get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    content += delta["text"]
                    yield delta["text"]
            elif ev.get("type") == "result":
                u = ev.get("usage") or {}
                # Token use per call, to keep an eye on the user's Claude limits.
                logger.warning(
                    "Claude Code tokens: in %s, cache write %s, cache read %s, out %s",
                    u.get("input_tokens"),
                    u.get("cache_creation_input_tokens"),
                    u.get("cache_read_input_tokens"),
                    u.get("output_tokens"),
                )
                if ev.get("is_error"):
                    error = str(ev.get("result") or ev.get("subtype") or "error")
                else:
                    final = ev.get("result")
        proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        errlog.seek(0)
        err = errlog.read().strip()[:300]
        errlog.close()
    if timed_out.is_set():
        raise ClaudeCodeError(f"Claude Code timed out after {timeout:g}s")
    if error:
        raise ClaudeCodeError(f"Claude Code failed: {error}")
    if proc.returncode:
        raise ClaudeCodeError(f"Claude Code exited {proc.returncode}: {err}")
    if not content and isinstance(final, str):
        content = final
        yield final
    return {"role": "assistant", "content": content, "tool_calls": None}
