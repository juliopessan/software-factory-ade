"""FF-014, parte 1: caminho ocupado, worktree sujo no --pr, credenciais, espaco no caminho, recusa sem data, teto."""
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402
from test_factory_ff009 import PR, RUN  # noqa: E402
from test_factory_unblock import Blocked  # noqa: E402

BEFORE, AFTER = "2000-01-01T00:00:00Z", "2999-01-01T00:00:00Z"
LEAK = "abc123xyz"
CI = ("--status", "PASS", "--kind", "ci", "--ref", RUN)


def put(cid, **campos):
    F.save({**F.load(cid), **campos})


class TestBusyPaths(Blocked):
    def test_unblock_to_build_or_qa_refuses_a_busy_path(self):
        for dst in ("build", "qa"):
            for column in ("build", "qa", "review"):
                with self.subTest(dst=dst, column=column):
                    cid = self.at_limit()
                    other = self.ready_approved()
                    put(other, column=column)
                    fake_github.install(self, headRefName=f"factory/{cid}")
                    args = ("--pr", PR, "--by", "joana") if dst == "qa" else ("--by", "joana")
                    before = self.stored(cid)
                    msg = self.err("unblock", cid, "--reason", "resolvido", *args)
                    path = F.load(other)["slices"][0]["paths"][0]
                    self.assertIn(f"caminho {path} ocupado por {other} (em {column})", msg)
                    self.assertEqual(self.stored(cid), before)
                    put(other, column="done")
                    self.assertEqual(self.unblock(cid, *args), 0)
                    self.assertEqual(F.load(cid)["column"], dst)
                    put(cid, column="done")

    def test_docs_slice_does_not_conflict(self):
        cid = self.ready_approved(("backend:src/api/", "docs:openwiki/"))
        put(cid, column="blocked", blocked_reason="limite de rework")
        other = self.ready_approved(("frontend:src/ui/", "docs:openwiki/"))
        put(other, column="build")
        self.assertEqual(self.unblock(cid, "--by", "joana"), 0)

    def test_busy_paths_skips_the_card_itself(self):
        cid = self.ready_approved(("backend:src/api/", "docs:openwiki/"))
        put(cid, column="build")
        self.assertEqual(F.busy_paths(), [(cid, "build", "src/api/")])
        self.assertEqual(F.busy_paths(skip=cid), [])


class TestDirtyWorktreeOnPr(Blocked):
    def test_refuses_before_asking_github(self):
        cid = self.at_limit()
        fake = fake_github.install(self)
        before = self.stored(cid)
        with mock.patch.object(F, "worktree_changes", return_value=["a.py"]), \
                mock.patch.object(F, "card_worktree", return_value="/wt"), \
                mock.patch.object(F, "in_progress", return_value=False):
            msg = self.err("unblock", cid, "--reason", "r", "--pr", PR, "--by", "joana")
        for part in ("mudanca pendente: a.py", "stash push -u", "repita o unblock"):
            self.assertIn(part, msg)
        for part in ("rework", "wiki-clean"):
            self.assertNotIn(part, msg)
        fake.assert_not_called()
        self.assertEqual(self.stored(cid), before)


class TestNoCredentialInMessages(Blocked):
    def test_url_with_credential_is_not_repeated(self):
        cid = self.at_limit()
        fake_github.install(self)
        for url in (f"{PR}?token={LEAK}", f"https://joana:{LEAK}@github.com/o/r/pull/1",
                    f"https://{LEAK}@github.com/o/r/pull/1"):
            with self.subTest(url=url):
                msg = self.err("unblock", cid, "--reason", "r", "--pr", url, "--by", "joana")
                self.assertIn("nao e uma URL https://github.com/", msg)
                self.assertNotIn(LEAK, msg)
        other = "https://github.com/outro/repo/pull/1"
        self.assertIn(other, self.err("unblock", cid, "--reason", "r", "--pr", other, "--by", "joana"))

    def test_pending_file_names_are_masked(self):
        cid = self.at_limit()
        fake_github.install(self)
        key = "gh" + "p_" + "a" * 24
        with mock.patch.object(F, "worktree_changes", return_value=[f"senha={LEAK}.txt", key]), \
                mock.patch.object(F, "card_worktree", return_value="/wt"), \
                mock.patch.object(F, "in_progress", return_value=False):
            msg = self.err("unblock", cid, "--reason", "r", "--pr", PR, "--by", "joana")
        self.assertNotIn(LEAK, msg)
        self.assertNotIn(key, msg)
        self.assertIn("senha=[removido]", msg)
        self.assertIn(F.SECRET_REMOVED, msg)


class TestShellPath(unittest.TestCase):
    def test_shell_quoting(self):
        for path in ("/tmp/a b", "/tmp/$HOME/x", "/tmp/$(touch x)", "/tmp/o'neil"):
            with self.subTest(path=path):
                self.assertEqual(shlex.split(F.shell_path(path)), [path])
        self.assertEqual(F.shell_path("/tmp/a b"), "'/tmp/a b'")
        self.assertEqual(F.shell_path("/tmp/$(x)"), "'/tmp/$(x)'")

    def test_any_assigned_value_leaves_the_file_name(self):
        for name, shown in (("senha=supersecreta.txt", "senha=[removido]"),
                            ("token=12345678", "token=[removido]"),
                            ("x/api_key: ab,cd ef.py", "x/api_key: [removido]"),
                            ("src/tokenizer.py", "src/tokenizer.py"), ("docs/senha.md", "docs/senha.md")):
            with self.subTest(name=name):
                self.assertEqual(F.pending_name(name), shown)

    def test_suggested_commands_keep_the_path_whole(self):
        for blocked in (False, True):
            with self.subTest(blocked=blocked), \
                    mock.patch.object(F, "worktree_changes", return_value=["a.py"]), \
                    mock.patch.object(F, "card_worktree", return_value="/tmp/a b"), \
                    mock.patch.object(F, "off_branch_worktree", return_value=None), \
                    mock.patch.object(F, "in_progress", return_value=False), \
                    mock.patch.object(F, "load", return_value={"id": "FF-001"}):
                with self.assertRaises(F.FactoryError) as refused:
                    F.require_clean_worktree("FF-001", "blocked" if blocked else None)
                command = next(p for p in str(refused.exception).split("`") if p.startswith("git -C"))
                self.assertEqual(shlex.split(command), ["git", "-C", "/tmp/a b", "stash", "push", "-u"])


class TestOldRefusalWithoutDate(Blocked):
    def test_unblock_by_person_dates_the_refusal(self):
        cid = self.refused_gate("merge")
        c = F.load(cid)
        del c["refused_at"]
        F.save(c)
        self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
        self.assertTrue(F.load(cid).get("refused_at"))
        self.run_cli("move", cid, "qa")
        self.verified(cid)
        for args in (("move", cid, "review"), ("evidence", cid, "--check", "ci-pr", *CI),
                     ("evidence", cid, "--check", "cross-platform", *CI),
                     ("delivery", cid, "--kind", "pr", "--url", PR), ("gate", cid, "merge", "suspend")):
            self.assertEqual(self.run_cli(*args), 0, args)
        approve = ("gate", cid, "merge", "approve", "--by", "joana")
        fake_github.install(self, mergedAt=BEFORE)
        self.assertIn("anterior a recusa", self.err(*approve))
        fake_github.install(self, mergedAt=AFTER)
        self.assertEqual(self.run_cli(*approve), 0)

    def test_existing_date_is_kept(self):
        cid = self.refused_gate("release")
        put(cid, refused_at="2001-01-01T00:00:00+00:00")
        self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
        self.assertEqual(F.load(cid)["refused_at"], "2001-01-01T00:00:00+00:00")


class TestMessages(Blocked):
    def test_ceiling_does_not_ask_to_unblock_without_pr(self):
        cid = self.at_limit()
        for _ in (1, 2):
            self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
            self.run_cli("move", cid, "qa")
            self.run_cli("rework", cid, "--reason", "de novo")
        put(cid, refused_at=F.now())
        msg = self.err("unblock", cid, "--reason", "r", "--by", "joana")
        for part in ("abra um card novo", "depois da recusa", "--pr <URL do PR>"):
            self.assertIn(part, msg)
        fake_github.install(self, mergedAt=BEFORE)
        msg = self.err("unblock", cid, "--reason", "r", "--pr", PR, "--by", "joana")
        for part in ("anterior a recusa", "abra um card novo", "depois da recusa: python3"):
            self.assertIn(part, msg)
        self.assertNotIn("sem --pr", msg)
        fake_github.install(self, mergedAt=AFTER)
        self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)


del Blocked  # so a base

if __name__ == "__main__":
    unittest.main()
