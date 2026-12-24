"""FF-005 v4: expansao de chaves, filtro sensivel nos caminhos expandidos, '$'' so fora de aspas, glob com '..'."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "bash_guard.py"


def guard(cmd, role="qa"):
    env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    env.pop("FACTORY_BASH_MODE", None)
    payload = {"tool_input": {"command": cmd}, "cwd": str(ROOT).replace("\\", "/"),
               "agent_id": "a", "agent_type": role}
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60).returncode


class V4Fixes(unittest.TestCase):
    def test_brace_expansion_denied(self):
        for c in ("cat {/etc/shadow,README.md}", "ls {/tmp,docs}", "grep -r x {/root,src}", "cat {.env,README.md}",
                  "cat README.md{,.bak}", "cat file{1..3}"):
            self.assertEqual(guard(c), 2, c)

    def test_quoted_braces_and_legit_braces_allowed(self):
        for c in ("grep -n 'a{2,3}' README.md", "jq '{a: .b}' /tmp/x.json", "grep -E \"x{1,2}\" README.md",
                  "gh api repos/{owner}/{repo}/pulls"):
            self.assertEqual(guard(c, "pr-review" if c.startswith("gh") else "qa"), 0, c)

    def test_dollar_quote_only_outside_quotes(self):
        self.assertEqual(guard("grep -n 'foo$' README.md"), 0)
        self.assertEqual(guard('grep "x$" README.md'), 0)
        self.assertEqual(guard("echo $'x'"), 2)
        self.assertEqual(guard('echo $"x"'), 2)

    def test_glob_cannot_read_sensitive_files(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            (Path(d) / ".env").write_text("TOKEN=x\n")
            (Path(d) / "k.pem").write_text("x\n")
            rel = os.path.relpath(d, ROOT).replace(os.sep, "/")
            for c in (f"cat {rel}/.en?", f"cat {rel}/.e*", f"cat {rel}/*.pe[m]"):
                self.assertEqual(guard(c), 2, c)

    def test_dotdot_after_glob_denied(self):
        self.assertEqual(guard("cat /tmp/x*/../../etc/passwd"), 2)
        self.assertEqual(guard("cat docs/*/../../README.md"), 2)


if __name__ == "__main__":
    unittest.main()
