"""FF-005 v5: o estrito nega escape, '#', ANSI-C e expansao de chaves FORA de aspas (nao tenta modelar)."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "bash_guard.py"


def guard(cmd, role="qa", strict=True):
    env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    env.pop("FACTORY_BASH_MODE", None)
    payload = {"tool_input": {"command": cmd}, "cwd": str(ROOT).replace("\\", "/")}
    if strict:
        payload.update(agent_id="a", agent_type=role)
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60).returncode


class V5SyntaxDenied(unittest.TestCase):
    def test_escaped_hash_comment_trick(self):
        for c in ("echo \\ # $'\\'' ; git push --force #'", "echo \\;# $'\\'' ; git push --force #'",
                  "cat \\ #x {.env,README.md}"):
            for role in ("qa", "pr-review"):
                self.assertEqual(guard(c, role), 2, f"{role}: {c}")

    def test_brace_expansion_with_quoted_or_escaped_parts(self):
        for c in ("cat {.env,READ\\ME.md}", 'cat {.env,""README.md}', 'cat {/proc/self/environ,""x}',
                  "cat {/etc/passwd,'README.md'}", 'ls {/tmp,"docs"}', "cat {a\\ b,c}", "cat {/etc/shadow,README.md}",
                  "cat {a,{b,c}}", "cat file{1..10..2}"):
            self.assertEqual(guard(c), 2, c)

    def test_backslash_hash_and_ansi_c_outside_quotes_denied(self):
        for c in ("echo a\\ b", "echo x # comentario", "echo a#b", "echo $'x'", 'echo $"x"'):
            self.assertEqual(guard(c), 2, c)

    def test_inside_quotes_stays_literal(self):
        for c in ("grep -n 'a\\.b' README.md", "grep -n 'foo$' README.md", 'grep "x$" README.md', "jq '{a: .b, c: 1}' /tmp/x.json",
                  'grep -E "x{1,2}" README.md', "grep -n 'a#b' README.md", "gh api repos/{owner}/{repo}/pulls",
                  "grep -E 'a|b' README.md", 'printf "%s\\n" ok', "cat docs/../README.md"):
            role = "pr-review" if c.startswith("gh") else "qa"
            self.assertEqual(guard(c, role), 0, c)


class V5MainModeUnchanged(unittest.TestCase):
    def test_main_mode_still_allows_comments(self):
        self.assertEqual(guard("echo ok # nota", strict=False), 0)


if __name__ == "__main__":
    unittest.main()
