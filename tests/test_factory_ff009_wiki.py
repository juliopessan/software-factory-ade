"""FF-009 item 4: wiki-clean desfaz o que o OpenWiki escreve fora de openwiki/. Git real em pasta temporaria."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import factory as F  # noqa: E402

WORKFLOW = ".github/workflows/openwiki-update.yml"
BLOCK = "\n<!-- OPENWIKI:START -->\n\n## OpenWiki\n\n<!-- OPENWIKI:END -->\n"
BASE = {"CLAUDE.md": "# Loja\n", WORKFLOW: "name: base\n", "src/a.py": "a\n", "openwiki/p.md": "p\n"}


class Case(unittest.TestCase):
    base = BASE

    def setUp(self):
        self.top = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.top, True)
        self.repo, self.tree = self.top / "loja", self.top / "wt"
        home = self.top / "estado"
        patcher = mock.patch.multiple(
            F, ROOT=home, LOCK=home / ".lock", DISPATCH=home / "dispatch.jsonl", CARDS=home / "cards",
            SPECS=home / "specs", REPORTS=home / "reports", TRAIL=home / "trail.jsonl", REPO=self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        for name, text in self.base.items():
            self.write(name, text, self.repo)
        self.git("add", "-A", cwd=self.repo)
        self.git("commit", "-qm", "base", cwd=self.repo)
        self.git("worktree", "add", "-q", "-b", "factory/FF-001", str(self.tree), cwd=self.repo)
        self.assertEqual(self.run_cli("open", "--title", "t", "--request", "r", "--criterion", "c")[0], 0)
        self.card(column="qa", slices=[{"owner": "backend", "paths": ["src/"]}])

    def card(self, **fields):
        c = F.load("FF-001")
        c.update(fields)
        F.save(c)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.tree), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True).stdout

    def write(self, name, text, top=None):
        path = (top or self.tree) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def read(self, name):
        return (self.tree / name).read_text()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = F.main(list(args))
        return rc, out.getvalue() + err.getvalue()

    def clean(self):
        return self.run_cli("wiki-clean", "FF-001")

    def openwiki_run(self):
        self.write("CLAUDE.md", self.base["CLAUDE.md"] + BLOCK)
        self.write("AGENTS.md", BLOCK.lstrip("\n"))
        self.write(WORKFLOW, "name: openwiki\n")


class TestWikiClean(Case):
    def test_undoes_side_effects_and_keeps_the_rest(self):
        self.openwiki_run()
        self.write("src/a.py", "novo\n")
        self.write("src/b.py", "b\n")
        self.write("openwiki/p.md", "pagina nova\n")
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.tree / "AGENTS.md").exists())
        self.assertEqual(self.read("CLAUDE.md"), "# Loja\n")
        self.assertEqual(self.read(WORKFLOW), "name: base\n")
        self.assertEqual([self.read("src/a.py"), self.read("src/b.py"), self.read("openwiki/p.md")],
                         ["novo\n", "b\n", "pagina nova\n"])
        self.assertIn("wiki_clean", F.TRAIL.read_text())
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertIn("nada a limpar", out)

    def test_staged_effects_leave_the_index_too(self):
        self.openwiki_run()
        self.git("add", "-A")
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_own_edit_survives_only_the_block_goes(self):
        self.write("CLAUDE.md", "# Loja\nregra nova\n" + BLOCK)
        self.git("add", "CLAUDE.md")
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertIn("CLAUDE.md=block-removed", out)
        self.assertEqual(self.read("CLAUDE.md"), "# Loja\nregra nova\n")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
        self.assertEqual(self.clean()[0], 0)
        self.assertEqual(self.read("CLAUDE.md"), "# Loja\nregra nova\n")

    def test_edit_without_block_is_not_touched(self):
        self.write("CLAUDE.md", "# Loja\nregra nova\n")
        self.assertEqual(self.clean()[0], 0)
        self.assertEqual(self.read("CLAUDE.md"), "# Loja\nregra nova\n")

    def test_symlink_is_not_followed(self):
        outside = self.top / "fora.md"
        outside.write_text("meu" + BLOCK)
        (self.tree / "AGENTS.md").symlink_to(outside)
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertEqual(outside.read_text(), "meu" + BLOCK)
        self.assertTrue((self.tree / "AGENTS.md").is_symlink())

    def test_workflow_inside_a_slice_is_a_conflict_after_the_trail(self):
        self.card(slices=[{"owner": "backend", "paths": [".github/"]}])
        self.openwiki_run()
        rc, out = self.clean()
        self.assertEqual(rc, 1, out)
        self.assertIn(WORKFLOW, out)
        self.assertEqual(self.read(WORKFLOW), "name: openwiki\n")
        self.assertFalse((self.tree / "AGENTS.md").exists())
        self.assertIn(WORKFLOW + "=conflict", F.TRAIL.read_text())

    def test_allowed_in_review_refused_elsewhere(self):
        self.openwiki_run()
        for column in ("backlog", "ready", "build", "blocked", "done"):
            self.card(column=column)
            self.assertEqual(self.clean()[0], 1, column)
        self.assertTrue((self.tree / "AGENTS.md").exists())
        self.card(column="review")
        self.assertEqual(self.clean()[0], 0)
        self.assertFalse((self.tree / "AGENTS.md").exists())

    def test_without_worktree_is_refused(self):
        self.git("worktree", "remove", str(self.tree), cwd=self.repo)
        rc, out = self.clean()
        self.assertEqual(rc, 1)
        self.assertIn("sem worktree", out)


class TestCrlf(Case):
    """Bytes com CRLF gravados direto: vale em qualquer sistema, como um checkout do Windows com autocrlf."""

    CRLF_BLOCK = BLOCK.replace("\n", "\r\n").encode()

    def setUp(self):
        super().setUp()
        self.git("config", "core.autocrlf", "true", cwd=self.repo)
        self.doc = self.tree / "CLAUDE.md"

    def test_own_edit_stays_crlf(self):
        self.doc.write_bytes(b"# Loja\r\nregra nova\r\n" + self.CRLF_BLOCK)
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertIn("CLAUDE.md=block-removed", out)
        self.assertEqual(self.doc.read_bytes(), b"# Loja\r\nregra nova\r\n")

    def test_pure_effect_is_reverted(self):
        self.doc.write_bytes(b"# Loja\r\n" + self.CRLF_BLOCK)
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertIn("CLAUDE.md=reverted", out)
        self.assertEqual(self.doc.read_bytes(), b"# Loja\r\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_dirty_only_in_the_index(self):
        self.doc.write_bytes(b"# Loja\r\n" + self.CRLF_BLOCK)
        self.git("add", "CLAUDE.md")
        self.doc.write_bytes(b"# Loja\r\n")
        self.assertEqual(F.wiki_block_action(self.tree, "CLAUDE.md"), "revert")
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.doc.read_bytes(), b"# Loja\r\n")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

    def test_block_in_the_middle_does_not_glue_lines(self):
        self.doc.write_bytes(b"A\r\n<!-- OPENWIKI:START -->\r\nx\r\n<!-- OPENWIKI:END -->\r\nB")
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.doc.read_bytes(), b"A\r\nB")


class TestAgentsFromBase(Case):
    base = {**BASE, "AGENTS.md": "# Agentes\n" + BLOCK}

    def test_agents_of_the_base_stays(self):
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.read("AGENTS.md"), "# Agentes\n" + BLOCK)
        self.write("AGENTS.md", "# Agentes\nnovo\n" + BLOCK)  # bloco ja estava no HEAD
        self.assertEqual(self.clean()[0], 0)
        self.assertEqual(self.read("AGENTS.md"), "# Agentes\nnovo\n" + BLOCK)


if __name__ == "__main__":
    unittest.main()
