"""Um teste por comentario do Copilot no PR 60 (21/12/2026)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import test_factory_gates as G  # noqa: E402
import test_gates_copilot as C  # noqa: E402

WEAK = "abc123xyz"


class Case(G.Cycle):
    def build(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        return cid

    def disk(self):
        return "".join(p.read_text(encoding="utf-8") for p in F.ROOT.rglob("*") if p.is_file() and p.name != ".lock")

    def status(self, cid, check):
        return next(e["status"] for e in F.effective(F.load(cid)) if e["check"] == check)

    def builder(self, cid, *files, changed):
        with mock.patch.object(F, "card_changes", return_value=changed):
            return self.report(cid, "builder", {"check": "local", "status": "NOT_RUN"}, files_changed=list(files))


class TestEvidenceRounds(Case):
    def checks(self, cid):
        for role in ("qa", "security"):
            self.report(cid, role, {"check": f"leitura-{role}", "status": "PASS", "kind": "read", "ref": "c1"})

    def test_card_already_in_qa_without_marker_must_verify_again(self):
        cid = self.in_qa()
        self.checks(cid)
        c = F.load(cid)
        del c["qa_since"]
        F.save(c)
        self.assertEqual(self.run_cli("move", cid, "review"), 1)
        self.assertEqual(self.run_cli("move", cid, "review"), 1)   # continua ate alguem verificar de novo
        self.checks(cid)
        self.assertEqual(self.run_cli("move", cid, "review"), 0)

    def test_pass_made_in_build_does_not_erase_a_fail(self):
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "criterio", "status": "FAIL"})
        self.run_cli("rework", cid, "--reason", "x")
        self.report(cid, "qa", {"check": "criterio", "status": "PASS", "kind": "ci", "ref": "https://github.com/o/r/actions/runs/1"})
        self.run_cli("move", cid, "qa")
        self.checks(cid)
        self.assertEqual(self.status(cid, "criterio"), "FAIL")
        self.assertEqual(self.run_cli("move", cid, "review"), 1)

    def test_fail_fixed_in_qa_does_not_come_back_after_rework(self):
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "criterio", "status": "FAIL"})
        self.report(cid, "qa", {"check": "criterio", "status": "PASS", "kind": "ci", "ref": "https://github.com/o/r/actions/runs/1"})
        self.run_cli("rework", cid, "--reason", "x")
        self.assertEqual(self.status(cid, "criterio"), "NOT_RUN")


class TestScope(Case):
    def test_agents_cannot_declare_the_scope_check(self):
        cid = self.build()
        for status in ("PASS", "NOT_RUN"):
            with self.assertRaises(F.FactoryError):
                self.report(cid, "builder", {"check": "escopo-do-builder", "status": status, "ref": "x"},
                            files_changed=["src/api/a.py"])
        self.assertEqual(self.run_cli("--actor", "docs", "evidence", cid, "--check", "escopo-do-docs",
                                      "--status", "NOT_RUN"), 1)

    def test_other_owners_slice_does_not_clear_the_violation(self):
        cid = self.ready_approved(("backend:src/api/", "docs:openwiki/"))
        self.run_cli("move", cid, "build")
        self.builder(cid, "openwiki/a.md", changed=["openwiki/a.md"])
        self.builder(cid, "src/api/a.py", changed=["openwiki/a.md", "src/api/a.py"])
        self.assertEqual(self.status(cid, "escopo-do-builder"), "FAIL")
        self.builder(cid, "src/api/a.py", changed=["src/api/a.py"])
        self.assertEqual(self.status(cid, "escopo-do-builder"), "PASS")

    def test_leftovers_are_returned_and_not_logged_as_ok(self):
        cid = self.build()
        self.builder(cid, "README.md", changed=["README.md"])
        out = self.builder(cid, "src/api/a.py", changed=["README.md", "src/api/a.py"])
        self.assertTrue(out["scope_violations"])
        self.assertNotIn("scope_ok", F.TRAIL.read_text(encoding="utf-8"))

    def test_sensitive_path_is_masked_in_the_violation(self):
        cid = self.build()
        out = self.builder(cid, "senha=" + WEAK, changed=None)
        self.assertNotIn(WEAK, self.disk() + json.dumps(out))


class TestNoDeadEnds(Case):
    def test_replan_with_the_missing_slice_clears_the_scope_fail(self):
        cid = self.build()
        self.builder(cid, "src/db/x.py", changed=["src/db/x.py"])
        self.run_cli("replan", cid, "--reason", "faltou a fatia do banco")
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve")
        self.run_cli("plan", cid, "--slice", "backend:src/api/,src/db/")
        self.run_cli("move", cid, "build")
        self.builder(cid, "src/db/x.py", changed=["src/db/x.py"])
        self.assertEqual(self.status(cid, "escopo-do-builder"), "PASS")

    def test_docs_may_legitimately_touch_the_file_afterwards(self):
        cid = self.ready_approved(("backend:src/api/", "docs:openwiki/"))
        self.run_cli("move", cid, "build")
        self.builder(cid, "openwiki/a.md", changed=["openwiki/a.md"])
        self.run_cli("move", cid, "qa")
        self.report(cid, "docs", {"check": "openwiki-update", "status": "PASS", "kind": "read", "ref": "r"},
                    files_changed=["openwiki/a.md"])
        self.run_cli("rework", cid, "--reason", "x")
        self.builder(cid, "src/api/a.py", changed=["openwiki/a.md", "src/api/a.py"])
        self.assertEqual(self.status(cid, "escopo-do-builder"), "PASS")

    def test_only_factory_scope_names_are_reserved(self):
        cid = self.in_qa()
        self.report(cid, "security", {"check": "escopo do diff", "status": "NOT_RUN"})

    def test_not_run_does_not_erase_a_fail(self):
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "criterio", "status": "FAIL"})
        self.report(cid, "qa", {"check": "criterio", "status": "NOT_RUN"})
        self.assertEqual(self.status(cid, "criterio"), "FAIL")


class TestCardChangesAgainstGit(C.TestCardChanges):
    def test_tag_named_like_the_base_does_not_hide_commits(self):
        self.commit(self.tree, "fora.txt")
        self.git("-c", "tag.gpgSign=false", "tag", "origin/main", "factory/FF-001")
        self.assertEqual(F.card_changes("FF-001"), ["fora.txt"])

    def test_local_branch_named_like_the_remote_base_does_not_hide_commits(self):
        self.commit(self.tree, "fora.txt")
        self.git("branch", "origin/main", "factory/FF-001")
        self.assertEqual(F.card_changes("FF-001"), ["fora.txt"])

    def test_committed_file_restored_locally_still_counts(self):
        self.commit(self.tree, "base.txt.novo")
        (self.tree / "base.txt.novo").unlink()
        self.assertIn("base.txt.novo", F.card_changes("FF-001"))

    def test_staged_only_change_counts(self):
        (self.tree / "base.txt").write_text("mudou")
        self.git("add", "base.txt", cwd=self.tree)
        (self.tree / "base.txt").write_text("x")
        self.assertIn("base.txt", F.card_changes("FF-001"))


class TestSecrets(Case):
    def test_quoted_field_name_and_passwd_are_masked(self):
        cid = self.in_qa()
        self.report(cid, "security", {"check": "x", "status": "NOT_RUN"},
                    findings=[{"text": '{"password": "%s"}' % WEAK}, {"text": "passwd: " + WEAK}])
        self.assertNotIn(WEAK, self.disk())

    def test_passwd_blocks_the_card_on_open(self):
        cid = self.open_card(request="usar passwd: " + WEAK)
        self.assertNotIn(WEAK, self.disk())
        self.assertTrue(F.load(cid)["secret_removed"])

    def test_check_ref_and_url(self):
        cid = self.in_qa()
        url = "https://ci.example/run?token=" + WEAK
        self.assertEqual(self.run_cli("evidence", cid, "--check", "a", "--status", "PASS", "--kind", "ci", "--ref", url), 1)
        with self.assertRaises(F.FactoryError):
            self.report(cid, "qa", {"check": "b", "status": "PASS", "kind": "ci", "ref": url})
        self.assertEqual(self.run_cli("evidence", cid, "--check", "senha=" + WEAK, "--status", "NOT_RUN"), 0)
        for role in ("qa", "security"):
            self.report(cid, role, {"check": f"l-{role}", "status": "NOT_RUN"})
        self.run_cli("move", cid, "review")
        self.approve_merge(cid)
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", url), 1)
        self.assertNotIn(WEAK, self.disk())


class TestSplitKeyNoise(C.TestSplitKey):
    def test_short_words_after_sk_name_are_allowed(self):
        self.assertEqual(self.guard("git add sk-fix docs src tests factory"), 0)

    def test_long_command_stays_fast(self):
        start = time.time()
        self.guard("echo " + "a " * 20000)
        self.assertLess(time.time() - start, 20)

    def test_branch_name_starting_with_sk_is_allowed(self):
        self.assertEqual(self.guard("git checkout sk-fix -b other-branch-name-long"), 0)


if __name__ == "__main__":
    unittest.main()
