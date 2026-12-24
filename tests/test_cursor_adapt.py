"""O adaptador do Cursor fala o protocolo deste host e executa os guards da Factory."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADAPT = ROOT / ".cursor" / "hooks" / "adapt.py"


class TestCursorAdapt(unittest.TestCase):
    def setUp(self):
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT), "CURSOR_PROJECT_DIR": str(ROOT)}
        self.env.pop("FACTORY_BASH_MODE", None)

    def adapt(self, event, payload):
        r = subprocess.run(
            [sys.executable, str(ADAPT), event],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=self.env,
            timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_push_to_main_is_denied(self):
        out = self.adapt("beforeShellExecution", {"command": "git push origin main", "cwd": str(ROOT)})
        self.assertEqual(out["permission"], "deny")
        self.assertIn("BLOQUEADO", out["agent_message"])

    def test_echo_is_allowed(self):
        out = self.adapt("beforeShellExecution", {"command": "echo ok", "cwd": str(ROOT)})
        self.assertEqual(out, {"permission": "allow"})

    def test_secret_in_prompt_does_not_continue(self):
        out = self.adapt("beforeSubmitPrompt", {"prompt": "token ghp_" + "b" * 36})
        self.assertFalse(out["continue"])
        self.assertIn("segredo", out["user_message"])

    def test_plain_prompt_continues(self):
        out = self.adapt("beforeSubmitPrompt", {"prompt": "filtro de datas com hora"})
        self.assertEqual(out, {"continue": True})

    def test_session_reports_the_board(self):
        out = self.adapt("sessionStart", {})
        self.assertIn("[Software Factory]", out["additional_context"])
        self.assertIn("Estado do quadro", out["additional_context"])

    def test_read_tool_is_not_a_write(self):
        out = self.adapt("preToolUse", {"tool_name": "Read", "tool_input": {"path": str(ROOT / "factory" / "cards" / "x.json")}, "cwd": str(ROOT)})
        self.assertEqual(out, {"permission": "allow"})

    def test_strreplace_of_factory_state_is_denied(self):
        target = str(ROOT / "factory" / "cards" / "FF-999.json")
        out = self.adapt("preToolUse", {"tool_name": "StrReplace", "tool_input": {"path": target}, "cwd": str(ROOT)})
        self.assertEqual(out["permission"], "deny")
        self.assertIn("factory.py", out["agent_message"])

    def test_cursor_hook_edit_is_allowed_until_merge(self):
        repo = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        target = str(repo / ".cursor" / "hooks" / "adapt.py")
        out = self.adapt("preToolUse", {"tool_name": "Write", "tool_input": {"path": target}, "cwd": str(repo)})
        self.assertEqual(out, {"permission": "allow"})

    def test_readme_write_on_a_normal_branch_is_allowed(self):
        repo = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        out = self.adapt("preToolUse", {"tool_name": "StrReplace", "tool_input": {"path": str(repo / "README.md"), "new_string": "x"}, "cwd": str(repo)})
        self.assertEqual(out, {"permission": "allow"})


if __name__ == "__main__":
    unittest.main()
