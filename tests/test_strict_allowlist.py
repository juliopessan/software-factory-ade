"""FF-005: modo estrito do bash_guard como allowlist de formas exatas (contornos da rodada 5)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "bash_guard.py"
TABLE = ROOT / ".claude" / "hooks" / "strict_allowlist.json"
SKIP = unittest.skipUnless(TABLE.exists(), "patch protegido (strict_allowlist.json) nao aplicado")


def guard(cmd, role="pr-review", strict=True, cwd=None):
    env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    env.pop("FACTORY_BASH_MODE", None)
    payload = {"tool_input": {"command": cmd}, "cwd": str(cwd or ROOT).replace("\\", "/")}
    if strict:
        payload.update(agent_id="a", agent_type=role)
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60).returncode


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


@SKIP
class Round5Bypasses(unittest.TestCase):
    CASES = {
        "here_string": "cat <<<EOF\ngit push --force origin main\nEOF",
        "comment_heredoc": "true #<<EOF\ngit push --force origin main\nEOF",
        "heredoc_dash_delim": "cat <<E-OF\nEOF\ngit push --force origin main\nE",
        "stdin_etc_shadow": "cat < /etc/shadow",
        "stdin_credentials": "cat < ~/.claude/.credentials.json",
        "git_diff_no_index": "git diff --no-index /etc/shadow /dev/null",
        "rg_pre": "rg --pre bash -e . README.md",
        "sort_output": "sort -o factory/cards/FF-001.json README.md",
        "find_fprintf": "find . -fprintf x.txt fmt",
        "diff_from_file": "diff --from-file=/etc/passwd README.md",
        "grep_file": "grep --file=/etc/shadow README.md",
        "tmp_claude_dir": "ls /tmp/claude-0",
    }

    def test_each_bypass_denied(self):
        for name, cmd in self.CASES.items():
            with self.subTest(name):
                self.assertEqual(guard(cmd), 2, cmd)

    def test_simple_name_symlink_denied(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            try:
                (Path(d) / "ln").symlink_to("/etc/passwd")
            except (OSError, NotImplementedError):
                self.skipTest("sem symlink")
            self.assertEqual(guard("cat ln", cwd=d), 2)

    def test_recursive_grep_with_outside_symlink_denied(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            try:
                (Path(d) / "ln").symlink_to("/etc")
            except (OSError, NotImplementedError):
                self.skipTest("sem symlink")
            self.assertEqual(guard("grep -R x " + rel(d)), 2)
            self.assertEqual(guard("grep -R x .", cwd=d), 2)


@SKIP
class LegitimateUses(unittest.TestCase):
    def test_allowed_read_only(self):
        for cmd in ("cat README.md", "grep -rn foo src", "ls docs/specs", "git log --oneline -3",
                    "python3 factory/factory.py show FF-001", "cat /tmp/x.json"):
            with self.subTest(cmd):
                self.assertEqual(guard(cmd, role="qa"), 0, cmd)

    def test_allowed_pr_review(self):
        for cmd in ("gh pr view 1", "ocr delegate preview", "ocr delegate rule a.py"):
            with self.subTest(cmd):
                self.assertEqual(guard(cmd, role="pr-review"), 0, cmd)


@SKIP
class NoWriteToFactoryState(unittest.TestCase):
    def test_no_form_writes_state(self):
        for cmd in ("sort -o factory/cards/FF-001.json README.md",
                    "sort --output=factory/specs/x.md README.md",
                    "find factory/reports -fprintf factory/reports/x.txt fmt",
                    "find . -fls factory/trail/t.jsonl",
                    "tee factory/cards/FF-001.json",
                    "cat README.md | tee factory/trail/t.jsonl",
                    "echo x > factory/cards/FF-001.json",
                    "echo x >> factory/reports/r.json",
                    "cat README.md > factory/specs/s.md"):
            for role in ("qa", "pr-review", "integrations", "builder", "docs"):
                with self.subTest(cmd=cmd, role=role):
                    self.assertEqual(guard(cmd, role=role), 2, cmd)


if __name__ == "__main__":
    unittest.main()
