"""FF-009: chave `sk-` partida entre argumentos (f, g) e falso positivo com nome comum (h)."""
import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
import bash_guard as G  # noqa: E402
from test_gates_copilot import HOOKS, run  # noqa: E402

# chaves falsas montadas por concatenacao: o texto deste arquivo nao pode parecer segredo
SK = "s" + "k-"
ANT = SK + "ant-"
LOW = "abcdefgh"
TAIL = "ijklmnopqrstuvwx"


def guard(command):
    payload = {"tool_input": {"command": command}, "cwd": str(ROOT)}
    return run(HOOKS / "bash_guard.py", json.dumps(payload).encode())


class Base(unittest.TestCase):
    def refused(self, command):
        out = guard(command)
        self.assertEqual(out.returncode, 2, command)
        self.assertIn(b"segredo", out.stderr, command)

    def allowed(self, command):
        out = guard(command)
        self.assertEqual(out.returncode, 0, f"{command}: {out.stderr!r}")


class TestSplitKeyFF009(Base):
    def test_f_short_tail(self):
        self.refused(f"printf %s%s {ANT}abcdefghijk lmnopq")

    def test_g_empty_argument_in_the_middle(self):
        self.refused(f"printf %s%s%s {ANT}{LOW} '' {TAIL}")

    def test_h_common_names_are_allowed(self):
        self.allowed(f"git diff -- {SK}fix another-long-filename")
        self.allowed(f"git diff -- {SK}fix documentation configuration")

    def test_h_digit_names_and_bare_prefix_are_allowed(self):
        self.allowed(f"git add {SK}feature2 docs src tests factory")
        self.allowed(f"grep -r {SK} src tests factory README")

    def test_bare_prefix_with_digit_body_is_refused(self):
        self.refused(f"printf %s%s {SK} abc123{LOW}{TAIL}")
        self.refused(f"printf %s%s%s {SK} ab1 {LOW}{TAIL}")

    def test_other_starts_still_refused(self):
        for command in (f"printf %s%s {SK} {LOW}{TAIL}",
                        f"printf %s%s {SK}Ab3{LOW} ijk lmnopqrs",
                        f"printf %s%s {SK}{LOW} {TAIL}",
                        f"printf %s%s {SK}fix abc123{TAIL}",
                        f"printf %s%s KEY={ANT}{LOW} {TAIL}",
                        f"printf %s%s -- s k-{LOW}{TAIL}",
                        f"printf %s%s -- {SK[:2]} -{LOW}{TAIL}"):
            self.refused(command)

    def test_other_formats_still_joined(self):
        self.refused(f"printf %s%s gh{'p_'}abcd efghijklmnopqrstuvwxyz")
        self.refused(f"printf %s%s%s AK{'IA'}ABCD '' EFGHIJKLMNOP")

    def test_join_pattern_really_drops_sk(self):
        self.assertNotEqual(G.JOIN_RE.pattern, G.STRONG_SECRET_RE.pattern)
        self.assertIsNone(G.JOIN_RE.search(SK + LOW + TAIL))


class TestPjoinDrive(unittest.TestCase):
    """pjoin e puro (posixpath): os casos com letra de unidade rodam em qualquer sistema."""

    def test_dotdot_stops_at_drive_root(self):
        base = "D:/a/R/R"
        self.assertEqual(G.pjoin(base, "../../../.."), "D:/")
        self.assertEqual(G.pjoin(base, "../../../../../x"), "D:/x")
        self.assertEqual(G.pjoin(base, "src"), "D:/a/R/R/src")
        self.assertEqual(G.pjoin("D:\\a\\R\\R", "..\\..\\..\\.."), "D:/")

    def test_absolute_drive_path_replaces_base(self):
        self.assertEqual(G.pjoin("D:/a/R/R", "C:/x/../y"), "C:/y")
        self.assertEqual(G.pjoin("/home/r", "C:/x/../y"), "C:/y")
        self.assertEqual(G.pjoin("/home/r", "C:/../.."), "C:/")

    def test_posix_unchanged(self):
        self.assertEqual(G.pjoin("/home/a/r", "src"), "/home/a/r/src")
        self.assertEqual(G.pjoin("/home/a/r", "../../../.."), "/")
        self.assertEqual(G.pjoin("/home/a/r", "/etc/../var"), "/var")
        self.assertEqual(G.pjoin("a/b", "../../.."), "..")


class TestLinearCost(unittest.TestCase):
    def test_many_words(self):
        for word in ("a", ANT, SK + "fix", SK + LOW):
            start = time.time()
            out = guard("echo " + (word + " ") * 40000)
            self.assertLess(time.time() - start, 20, word)
            self.assertIn(out.returncode, (0, 2), word)


if __name__ == "__main__":
    unittest.main()
