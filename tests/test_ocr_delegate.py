"""bash_guard em modo ESTRITO para `ocr` (card FF-001, docs/specs/ocr-delegate.md).

A parte protegida ja esta na main: `strict_ocr` em .claude/hooks/bash_guard.py (modo estrito) e a negacao de
`ocr review|scan|config` no modo principal (main_check). Os testes de 'permitido' e de negado passam.
Estes testes usam o modo estrito (agent_id + agent_type).
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "bash_guard.py"


def run(cmd, role="pr-review"):
    env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    env.pop("FACTORY_BASH_MODE", None)
    payload = {"tool_input": {"command": cmd}, "cwd": str(ROOT), "agent_id": "a", "agent_type": role}
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60).returncode


class TestOcrDelegate(unittest.TestCase):
    def test_pr_review_allowed(self):
        for c in ("ocr delegate preview", "ocr delegate rule src/a.py"):
            self.assertEqual(run(c), 0, c)

    def test_pr_review_denied(self):
        for c in ("ocr review", "ocr scan", "ocr config provider", "ocr delegate", "ocr delegate rule",
                  "ocr delegate preview; ocr review"):
            self.assertEqual(run(c), 2, c)

    def test_other_roles_denied(self):
        for role in ("qa", "security", "docs", "builder", "integrations"):
            for c in ("ocr delegate preview", "ocr delegate rule src/a.py"):
                self.assertEqual(run(c, role), 2, f"{role}: {c}")


if __name__ == "__main__":
    unittest.main()
