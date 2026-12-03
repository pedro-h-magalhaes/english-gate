"""Tests for the english-gate hook: run the script as Claude Code would, with JSON on stdin."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "hooks" / "english_gate.py"
CONVERSE = "mcp__plugin_voicemode_voicemode__converse"


class GateTest(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)

    def run_hook(self, event, session="s1", **fields):
        payload = {"hook_event_name": event, "session_id": session, **fields}
        env = {**os.environ, "CLAUDE_PLUGIN_DATA": self.data_dir.name}
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        return json.loads(result.stdout) if result.stdout.strip() else None

    def prompt(self, text, session="s1"):
        return self.run_hook("UserPromptSubmit", session, prompt=text)

    def added_context(self, output):
        return (output or {}).get("hookSpecificOutput", {}).get("additionalContext", "")

    # Toggle

    def test_gate_starts_off(self):
        self.assertIsNone(self.prompt("can you help me with this"))

    def test_en_turns_on_and_is_answered_by_the_hook(self):
        output = self.prompt("/en")
        self.assertEqual(output["decision"], "block")
        self.assertIn("ON", output["reason"])
        self.assertIn("English gate is ON", self.added_context(self.prompt("can you help me")))

    def test_namespaced_command_also_toggles(self):
        self.assertIn("ON", self.prompt("/english-gate:en")["reason"])
        self.assertIn("OFF", self.prompt("/english-gate:pt")["reason"])
        self.assertIsNone(self.prompt("can you help me"))

    def test_pt_turns_off(self):
        self.prompt("/en")
        output = self.prompt("/pt")
        self.assertEqual(output["decision"], "block")
        self.assertIn("OFF", output["reason"])

    # When the gate acts

    def test_one_word_message_passes(self):
        self.prompt("/en")
        self.assertIsNone(self.prompt("thanks"))

    def test_other_slash_commands_pass(self):
        self.prompt("/en")
        self.assertIsNone(self.prompt("/config"))

    def test_rules_say_for_this_message_only(self):
        self.prompt("/en")
        self.assertIn("for this message only", self.added_context(self.prompt("help me please")))

    # Voice

    def test_converse_gets_the_rules_before_and_after(self):
        self.prompt("/en")
        for event in ("PreToolUse", "PostToolUse"):
            output = self.run_hook(event, tool_name=CONVERSE)
            self.assertIn("voice", self.added_context(output))

    def test_converse_untouched_when_off(self):
        self.assertIsNone(self.run_hook("PostToolUse", tool_name=CONVERSE))

    # skip:

    def test_skip_passes_one_message(self):
        self.prompt("/en")
        context = self.added_context(self.prompt("skip: me ajuda com isso"))
        self.assertIn("not judged", context)
        self.assertNotIn("/pt", context)

    def test_three_skips_in_a_row_suggest_pt(self):
        self.prompt("/en")
        self.prompt("skip: um")
        self.prompt("skip: dois")
        self.assertIn("/pt", self.added_context(self.prompt("skip: três")))

    def test_a_gated_message_resets_the_streak(self):
        self.prompt("/en")
        self.prompt("skip: um")
        self.prompt("skip: dois")
        self.prompt("can you help me")
        self.assertNotIn("/pt", self.added_context(self.prompt("skip: três")))

    def test_five_skips_in_a_session_suggest_pt(self):
        self.prompt("/en")
        for text in ("skip: a", "skip: b", "help me please", "skip: c", "skip: d"):
            self.prompt(text)
        self.assertIn("/pt", self.added_context(self.prompt("skip: e")))

    # Leaving the gate

    def test_off_notice_once_after_pt(self):
        self.prompt("/en")
        self.prompt("can you help me")
        self.prompt("/pt")
        self.assertIn("OFF", self.added_context(self.prompt("me ajuda com isso")))
        self.assertIsNone(self.prompt("e com isso aqui"))

    def test_no_off_notice_for_a_session_never_gated(self):
        self.prompt("/en", session="other")
        self.prompt("/pt", session="other")
        self.assertIsNone(self.prompt("me ajuda", session="fresh"))

    def test_stop_blocks_correction_format_when_off(self):
        self.prompt("/en")
        self.prompt("can you help me")
        self.prompt("/pt")
        output = self.run_hook(
            "Stop", last_assistant_message="⚠️ Unnatural phrasing\n\n❌ a\n✅ b"
        )
        self.assertEqual(output["decision"], "block")

    def test_stop_blocks_spoken_correction_from_transcript(self):
        self.prompt("/en")
        self.prompt("can you help me")
        self.prompt("/pt")
        transcript = Path(self.data_dir.name) / "t.jsonl"
        lines = [
            {"type": "user", "message": {"content": "me ajuda"}},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": CONVERSE,
                 "input": {"message": "You said: x. Better would be: y. Repeat after me: y."}}
            ]}},
        ]
        transcript.write_text("\n".join(json.dumps(l) for l in lines))
        output = self.run_hook("Stop", transcript_path=str(transcript))
        self.assertEqual(output["decision"], "block")

    def test_stop_lets_normal_reply_through(self):
        self.prompt("/en")
        self.prompt("can you help me")
        self.prompt("/pt")
        self.assertIsNone(self.run_hook("Stop", last_assistant_message="Claro, aqui está."))

    def test_stop_ignores_sessions_never_gated(self):
        output = self.run_hook("Stop", last_assistant_message="Unnatural phrasing", session="x")
        self.assertIsNone(output)

    def test_stop_does_not_loop(self):
        self.prompt("/en")
        self.prompt("can you help me")
        self.prompt("/pt")
        output = self.run_hook(
            "Stop", last_assistant_message="Unnatural phrasing", stop_hook_active=True
        )
        self.assertIsNone(output)


if __name__ == "__main__":
    unittest.main()
