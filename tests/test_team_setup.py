"""Prontidao para o time (Mac + Windows): agente principal, fim de linha, lock no Windows (simulado), doctor."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import doctor as D  # noqa: E402
import factory as F  # noqa: E402


class FakeMsvcrt:
    LK_LOCK, LK_UNLCK = 1, 0

    def __init__(self, fail_first=0):
        self.calls, self.fail = [], fail_first

    def locking(self, fd, mode, n):
        if mode == self.LK_LOCK and self.fail:
            self.fail -= 1
            raise OSError("ocupado")
        self.calls.append(mode)


class TestTeamSetup(unittest.TestCase):
    def test_main_session_agent_is_the_orchestrator(self):
        s = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(s.get("agent"), "chief-of-staff")
        self.assertTrue((ROOT / ".claude" / "agents" / "chief-of-staff.md").exists())

    def test_gitattributes_forces_lf(self):
        ga = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        for ext in ("*.sh", "*.py", "*.json", "*.yml", "*.md"):
            self.assertRegex(ga, rf"(?m)^{ext.replace('*', r'\*')}\s+text eol=lf$")
        for p in ("factory/wt.sh", ".claude/hooks/bash_guard.py", "factory/factory.py"):
            self.assertNotIn(b"\r\n", (ROOT / p).read_bytes(), p)

    def test_windows_lock_uses_msvcrt_and_retries(self):
        fake = FakeMsvcrt(fail_first=2)
        with mock.patch.object(F, "fcntl", None), mock.patch.object(F, "msvcrt", fake, create=True):
            with F.locked():
                self.assertEqual(fake.calls, [FakeMsvcrt.LK_LOCK])          # pegou depois de 2 tentativas
            self.assertEqual(fake.calls, [FakeMsvcrt.LK_LOCK, FakeMsvcrt.LK_UNLCK])

    def test_no_lock_backend_refuses_to_write(self):
        with mock.patch.object(F, "fcntl", None), mock.patch.object(F, "msvcrt", None, create=True):
            with self.assertRaises(F.FactoryError):
                with F.locked():
                    pass

    def test_doctor_reports_structure_and_core_checks(self):
        r = D.collect()
        names = {c["name"] for c in r["checks"]}
        for n in ("python", "git", "bash (hooks, wt.sh)", "lock do estado", "lock pega e solta", "fim de linha LF", "agente principal configurado"):
            self.assertIn(n, names)
        by = {c["name"]: c for c in r["checks"]}
        self.assertTrue(by["lock pega e solta"]["ok"], by["lock pega e solta"])
        self.assertTrue(by["agente principal configurado"]["ok"])
        self.assertTrue(all(set(c) == {"name", "ok", "required", "detail", "fix"} for c in r["checks"]))
        self.assertFalse(any(not c["ok"] and not c["fix"] for c in r["checks"]))   # toda falha diz como consertar

    def test_docs_are_linked(self):
        doc = (ROOT / "docs" / "specs" / "team-setup.md").read_text(encoding="utf-8")
        for frag in ("factory/doctor.py", "chief-of-staff", "Windows", "macOS", "Roteiro de aceitacao"):
            self.assertIn(frag, doc)
        self.assertIn("team-setup.md", (ROOT / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class BashGuardWindowsPaths(unittest.TestCase):
    def test_pjoin_understands_drive_letters(self):
        import importlib.util
        import sys
        sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
        spec = importlib.util.spec_from_file_location("bg_paths", ROOT / ".claude" / "hooks" / "bash_guard.py")
        bg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bg)
        self.assertEqual(bg.pjoin("C:\\a\\b", "C:/x/y"), "C:/x/y")  # absoluto do Windows nao vira relativo
        self.assertEqual(bg.pjoin("C:\\a\\b", "..\\c"), "C:/a/c")
        self.assertEqual(bg.pjoin("/r", "x"), "/r/x")
        self.assertEqual(bg.pjoin("/r", "/abs"), "/abs")
