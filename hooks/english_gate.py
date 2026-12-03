#!/usr/bin/env python3
"""Hooks for Claude Code that gate the user's chat and voice input behind natural English.

One entry point handles every event the plugin registers, picked by `hook_event_name`:

- UserPromptSubmit: answers `/en` and `/pt` itself, handles `skip:`, and injects
  the gate rules into each chat message while the gate is on.
- PreToolUse and PostToolUse on the voicemode `converse` tool: inject the rules
  for the spoken transcript, which never passes through UserPromptSubmit.
- Stop: while the gate is off, blocks a reply that still uses the correction
  format, so the agent cannot stay stuck in the gate.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES_FILE = ROOT / "rules" / "gate.md"
STATE_DIR = Path(
    os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".claude" / "english-gate"
)
STATE_FILE = STATE_DIR / "state.json"

TOGGLE = re.compile(r"^/(?:english-gate:)?(en|pt)\s*$", re.IGNORECASE)
SKIP = re.compile(r"^\s*skip:\s*", re.IGNORECASE)
CORRECTION_MARKERS = ("Unnatural phrasing", "Repeat after me:")
SKIP_STREAK_LIMIT = 3
SKIP_SESSION_LIMIT = 5
MAX_SESSIONS = 50

ON_HEADER = "English gate is ON for this message only. Apply these rules to it:\n\n"
VOICE_HEADER = (
    "English gate is ON. The user's speech returned by this voicemode converse call "
    "is gated by these rules (see the voice section):\n\n"
)
OFF_NOTICE = (
    "English gate is OFF. The user turned it off with /pt. Ignore the gate rules "
    "from earlier messages: do not judge their English, do not ask them to repeat "
    "anything, and carry out their request normally."
)
SKIP_NOTE = (
    "English gate: the user started this message with 'skip:', so this one message "
    "is not judged. Ignore the 'skip:' prefix and carry out the request in English."
)
SKIP_SUGGEST = (
    " At the end of your reply, suggest in one line that they turn the gate off "
    "with /pt, since they are skipping it often."
)
STOP_REASON = (
    "The English gate is off, but your reply still used the gate's correction "
    "format. Do not judge the user's English or ask them to repeat anything: "
    "carry out their request now."
)


def load_state():
    """Read the state file, or return the default state when it is missing or broken."""
    try:
        state = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        state = {}
    state.setdefault("on", False)
    state.setdefault("sessions", {})
    return state


def save_state(state):
    """Write the state file, keeping only the most recently seen sessions."""
    sessions = state["sessions"]
    if len(sessions) > MAX_SESSIONS:
        newest = sorted(sessions, key=lambda s: sessions[s].get("seen", 0))[-MAX_SESSIONS:]
        state["sessions"] = {s: sessions[s] for s in newest}
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)


def session_of(state, session_id):
    """Return this session's record, creating it on first sight."""
    record = state["sessions"].setdefault(
        session_id or "unknown",
        {"gated": False, "skip_streak": 0, "skip_total": 0, "off_notice": False},
    )
    record["seen"] = time.time()
    return record


def rules():
    """Return the gate rules the model receives."""
    return RULES_FILE.read_text()


def context(event, text):
    """Build the hook output that adds `text` to the model's context."""
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def toggle(state, command):
    """Turn the gate on (`en`) or off (`pt`) and return the message shown to the user."""
    turning_on = command.lower() == "en"
    state["on"] = turning_on
    for record in state["sessions"].values():
        record["skip_streak"] = 0
        record["skip_total"] = 0
        record["off_notice"] = (not turning_on) and record.get("gated", False)
    if turning_on:
        return "🇬🇧 English gate: ON. From your next message, write or speak in English."
    return "English gate: OFF."


def off_notice(record, event):
    """Return the one-time OFF notice for a session that was gated, if it is still owed."""
    if not record.get("off_notice"):
        return None
    record["off_notice"] = False
    return context(event, OFF_NOTICE)


def on_prompt(state, record, prompt):
    """Handle a chat message: toggles, `skip:`, and the gate itself."""
    match = TOGGLE.match(prompt.strip())
    if match:
        return {"decision": "block", "reason": toggle(state, match.group(1))}
    if prompt.lstrip().startswith("/"):
        return None
    if not state["on"]:
        return off_notice(record, "UserPromptSubmit")
    if SKIP.match(prompt):
        record["skip_streak"] += 1
        record["skip_total"] += 1
        note = SKIP_NOTE
        if (
            record["skip_streak"] % SKIP_STREAK_LIMIT == 0
            or record["skip_total"] == SKIP_SESSION_LIMIT
        ):
            note += SKIP_SUGGEST
        return context("UserPromptSubmit", note)
    if len(prompt.split()) <= 1:
        return None
    record["skip_streak"] = 0
    record["gated"] = True
    return context("UserPromptSubmit", ON_HEADER + rules())


def on_converse(state, record, event):
    """Handle a voicemode converse call, before it runs or after it returns."""
    if not state["on"]:
        return off_notice(record, event)
    record["gated"] = True
    return context(event, VOICE_HEADER + rules())


def last_turn_text(transcript_path):
    """Return the agent's text and spoken messages since the user's last message."""
    try:
        lines = Path(transcript_path).read_text().splitlines()
    except (OSError, TypeError):
        return ""
    parts = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") == "user":
            is_tool_result = isinstance(content, list) and all(
                isinstance(c, dict) and c.get("type") == "tool_result" for c in content
            )
            if not is_tool_result:
                break
            continue
        if entry.get("type") != "assistant" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif block.get("type") == "tool_use" and block.get("name", "").endswith("__converse"):
                parts.append(str((block.get("input") or {}).get("message", "")))
    return "\n".join(parts)


def on_stop(state, record, data):
    """While the gate is off, block a reply that still uses the correction format."""
    if state["on"] or not record.get("gated") or data.get("stop_hook_active"):
        return None
    text = data.get("last_assistant_message") or last_turn_text(data.get("transcript_path"))
    if any(marker in text for marker in CORRECTION_MARKERS):
        return {"decision": "block", "reason": STOP_REASON}
    return None


def handle(data):
    """Route one hook event and return its output, or None for no output."""
    state = load_state()
    record = session_of(state, data.get("session_id"))
    event = data.get("hook_event_name")
    if event == "UserPromptSubmit":
        output = on_prompt(state, record, data.get("prompt", ""))
    elif event in ("PreToolUse", "PostToolUse"):
        output = on_converse(state, record, event)
    elif event == "Stop":
        output = on_stop(state, record, data)
    else:
        output = None
    save_state(state)
    return output


def main():
    """Read the hook input from stdin and print the hook output, if any."""
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    output = handle(data)
    if output:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
