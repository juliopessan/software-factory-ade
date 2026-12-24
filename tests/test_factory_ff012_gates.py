"""FF-013: worktree limpo no gate merge, done reconfere o commit, mensagem do rebase."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402
from test_factory_ff009 import Review  # noqa: E402

REAL_WORKTREE_CHANGES = F.worktree_changes  # capturada antes de qualquer fake


class CleanWorktree(Review):
    """Worktree de factory/<id> em repositorio git temporario de verdade; so o GitHub e simulado."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo, self.tree = Path(tmp.name) / "repo", Path(tmp.name) / "wt"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / ".gitignore").write_text("*.log\n")
        (self.repo / "a.py").write_text("x = 1\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "um")
        self.cid = self.waiting_merge()
        self.github = fake_github.install(self)
        for name, value in (("REPO", self.repo), ("worktree_changes", REAL_WORKTREE_CHANGES)):
            patcher = mock.patch.object(F, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)

    def add_tree(self):
        self.git("worktree", "add", "-q", "-b", f"factory/{self.cid}", str(self.tree))

    def refused(self):
        msg = self.err("gate", self.cid, "merge", "approve", "--by", "joana")
        self.github.assert_not_called()
        self.assertEqual(F.load(self.cid)["gates"]["merge"], "suspended")
        return msg

    def approves(self):
        self.assertEqual(self.approve(self.cid), 0)

    def test_modified_file(self):
        self.add_tree()
        (self.tree / "a.py").write_text("x = 2\n")
        msg = self.refused()
        for part in ("a.py", f"wiki-clean {self.cid}", "stash push -u", "rework"):
            self.assertIn(part, msg)

    def test_new_files_are_listed_up_to_five(self):
        self.add_tree()
        (self.tree / "openwiki").mkdir()
        for n in range(7):
            (self.tree / "openwiki" / f"n{n}.md").write_text("x")
        msg = self.refused()
        self.assertIn("openwiki/n4.md e mais 2", msg)
        self.assertNotIn("n5.md", msg)

    def test_rename_reports_only_the_new_name(self):
        self.add_tree()
        subprocess.run(["git", "-C", str(self.tree), "mv", "a.py", "b.py"], check=True, capture_output=True)
        self.assertEqual(F.worktree_changes(self.cid), ["b.py"])

    def test_git_failure_refuses(self):
        self.add_tree()
        real = F._git

        def git(*args, **kw):
            if "status" in args:
                return subprocess.CompletedProcess([], 128, b"", b"")
            return real(*args, **kw)

        with mock.patch.object(F, "_git", side_effect=git):
            self.assertIn("git status falhou", self.refused())

    def test_clean_with_ignored_file(self):
        self.add_tree()
        (self.tree / "saida.log").write_text("x")
        self.approves()

    def test_no_worktree(self):
        self.approves()

    def test_deleted_folder(self):
        self.add_tree()
        self.tree.rename(self.tree.with_name("outro"))
        self.approves()

    def test_refuse_does_not_check_the_worktree(self):
        self.add_tree()
        (self.tree / "a.py").write_text("x = 2\n")
        self.assertEqual(self.run_cli("gate", self.cid, "merge", "refuse", "--by", "joana"), 0)


class TestDoneRechecks(Review):
    def approved(self):
        cid = self.waiting_merge()
        fake_github.install(self)
        self.assertEqual(self.approve(cid), 0)
        self.run_cli("gate", cid, "release", "suspend")
        self.run_cli("gate", cid, "release", "approve")
        return cid

    def test_same_local_branch_uses_the_stored_proof(self):
        cid = self.approved()
        fake = fake_github.install(self)
        self.assertEqual(self.run_cli("move", cid, "done"), 0)
        fake.assert_not_called()

    def test_new_local_commit_asks_for_a_new_proof(self):
        cid = self.approved()
        fake = fake_github.install(self, local="b" * 40)
        self.assertIn("codigo posterior a versao verificada", self.err("move", cid, "done"))
        fake.assert_called_once()
        self.assertEqual(F.load(cid)["column"], "review")

    def test_deleted_local_branch_keeps_the_proof(self):
        cid = self.approved()
        fake = fake_github.install(self)
        with mock.patch.object(F, "branch_sha", side_effect=lambda n: "b" * 40 if n.startswith("origin/") else None):
            self.assertEqual(self.run_cli("move", cid, "done"), 0)
        fake.assert_not_called()


class TestDivergedMessage(Review):
    def test_message_covers_both_ways_out(self):
        cid = self.waiting_merge()
        card = F.load(cid)
        sha = F._git("rev-parse", "HEAD").stdout.decode().strip()  # a versao verificada precisa existir no clone
        card["verified"] = sha
        F.save(card)
        fake_github.install(self, local=sha)
        msg = self.err("gate", cid, "merge", "approve", "--by", "joana")
        for part in (f"git diff {sha} aaaaaaaaaaaa", f"factory.py rework {cid}",
                     f"git branch -m factory/{cid} backup/{cid}-{sha[:12]}",
                     f"git fetch origin pull/1/head:factory/{cid}", "abra outro PR"):
            self.assertIn(part, msg)


del Review  # so a base; os testes dela rodam no proprio modulo

if __name__ == "__main__":
    unittest.main()
