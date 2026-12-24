"""FF-005 v3: correcoes do QA e do Security sobre o guard estrito."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "bash_guard.py"
TABLE = ROOT / ".claude" / "hooks" / "strict_allowlist.json"


def guard(cmd, role="qa"):
    env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    env.pop("FACTORY_BASH_MODE", None)
    payload = {"tool_input": {"command": cmd}, "cwd": str(ROOT).replace("\\", "/"),
               "agent_id": "a", "agent_type": role}
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60).returncode


class TableIsMandatory(unittest.TestCase):
    """Sem a tabela o guard nega os leitores (falha fechada): ela PRECISA existir e ser JSON valido."""

    def test_table_present_and_valid(self):
        data = json.loads(TABLE.read_text(encoding="utf-8"))
        self.assertIsInstance(data.get("readers"), dict)
        for cmd in ("cat", "grep", "egrep", "fgrep", "rg", "ls", "sort", "diff"):
            self.assertIn(cmd, data["readers"], cmd)


class V3Fixes(unittest.TestCase):
    def test_ansi_c_quotes_denied(self):
        hidden = "echo $'\\' <<EOF '\\'\ngit push --force origin main\nEOF"
        for role in ("pr-review", "integrations", "qa"):
            self.assertEqual(guard(hidden, role), 2, role)
            self.assertEqual(guard('echo $"x"', role), 2, role)

    def test_glob_cannot_list_tmp(self):
        for c in ("grep -r x /tmp/claude-0/s/*", "ls -d /tmp/*", "cat /tmp/claude-*/s/*/x"):
            self.assertEqual(guard(c), 2, c)

    def test_egrep_fgrep_allowed(self):
        for c in ("egrep foo README.md", "fgrep foo README.md"):
            self.assertEqual(guard(c), 0, c)

    def test_git_C_outside_roots_denied(self):
        self.assertEqual(guard("git -C /etc log"), 2)
        self.assertEqual(guard("git -C . log --oneline -1"), 0)

    def test_diff_recursive_denied(self):
        self.assertEqual(guard("diff -r docs tests"), 2)
        self.assertEqual(guard("diff -u README.md README.md"), 0)


if __name__ == "__main__":
    unittest.main()
