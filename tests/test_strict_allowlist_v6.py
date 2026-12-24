"""FF-005 v6: ${...} nao esconde heredoc e [^x] nao contorna o filtro de arquivo sensivel."""
import json
import os
import subprocess
import sys
import tempfile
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


class V6(unittest.TestCase):
    def test_param_expansion_cannot_hide_heredoc(self):
        hidden = "echo ${x:- <<EOF }\ngit push --force origin main\nEOF"
        for role in ("pr-review", "integrations", "qa"):
            self.assertEqual(guard(hidden, role), 2, role)
        self.assertEqual(guard("echo ${HOME}"), 2)

    def test_param_expansion_in_main_mode_does_not_strip_body(self):
        # no modo principal o corpo nao pode sumir da analise: a linha 'git push --force' precisa ser vista (e negada)
        self.assertEqual(guard("echo ${x:- <<EOF }\ngit push --force origin main\nEOF", strict=False), 2)

    def test_negated_glob_denied(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            (Path(d) / ".env").write_text("TOKEN=x\n")
            rel = os.path.relpath(d, ROOT).replace(os.sep, "/")
            for c in (f"cat {rel}/.e[^x]v", f"cat {rel}/.[^x]nv", "cat .git/[^x]onfig"):
                self.assertEqual(guard(c), 2, c)

    def test_legit_still_allowed(self):
        for c in ("grep -n 'a${b}' README.md", "grep -n '[^a-z]' README.md", "cat README.md", "ls docs/*.md"):
            self.assertEqual(guard(c), 0, c)


if __name__ == "__main__":
    unittest.main()
