"""FF-013, correcao 1: recusa humana nao e desfeita por merge antigo, CI no gate merge, --by, dicas e done."""
import json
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
from test_factory_unblock import FORCE, SECRET, Blocked  # noqa: E402

BEFORE, AFTER = "2000-01-01T00:00:00Z", "2999-01-01T00:00:00Z"


class TestRefusalIsNotUndone(Blocked):
    def test_merge_must_be_after_the_refusal(self):
        for name in ("merge", "release"):
            with self.subTest(gate=name):
                cid = self.refused_gate(name)
                self.assertTrue(F.load(cid)["refused_at"])
                fake_github.install(self, mergedAt=BEFORE)
                before = self.stored(cid)
                msg = self.err("unblock", cid, "--reason", "r", "--pr", PR, "--by", "joana")
                for part in ("anterior a recusa", "sem --pr", f"unblock {cid} --reason", "--by <pessoa que decidiu>"):
                    self.assertIn(part, msg)
                self.assertNotIn("<URL do PR>", msg)
                self.assertEqual(self.stored(cid), before)
                fake_github.install(self, mergedAt=AFTER)
                self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)
                c = self.assert_out(cid, "qa", f"gate-{name}", "joana")
                self.assertTrue(c["refused_at"])  # o unblock nao apaga a recusa
                F.save({**c, "column": "done"})  # libera o caminho para a proxima volta

    def test_old_card_without_date_refuses(self):
        cid = self.refused_gate("merge")
        c = F.load(cid)
        del c["refused_at"]
        F.save(c)
        fake_github.install(self, mergedAt=AFTER)
        self.assert_refused(cid, "--pr", PR, "--by", "joana")
        self.assertNotIn("--pr", F.unblock_hint(F.load(cid)))

    def test_dates_compare_with_timezone(self):
        card = {"refused_at": "2026-12-22T12:00:00+00:00"}
        self.assertTrue(F.merge_before_refusal(card, "2026-12-22T12:00:00Z"))
        self.assertTrue(F.merge_before_refusal(card, "2026-12-22T13:00:00+02:00"))
        self.assertFalse(F.merge_before_refusal(card, "2026-12-22T12:00:01Z"))
        self.assertTrue(F.merge_before_refusal(card, "ontem"))
        self.assertFalse(F.merge_before_refusal({}, "ontem"))

    def test_refusal_is_remembered_on_every_path(self):
        cid = self.refused_gate("merge")
        refused = F.load(cid)["refused_at"]
        self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
        self.run_cli("move", cid, "qa")
        self.verified(cid)
        for args in (("move", cid, "review"),
                     ("evidence", cid, "--check", "ci-pr", "--status", "PASS", "--kind", "ci", "--ref", RUN),
                     ("evidence", cid, "--check", "cross-platform", "--status", "PASS", "--kind", "ci", "--ref", RUN),
                     ("delivery", cid, "--kind", "pr", "--url", PR), ("gate", cid, "merge", "suspend")):
            self.assertEqual(self.run_cli(*args), 0, args)
        fake_github.install(self, mergedAt=BEFORE)
        self.assertIn("anterior a recusa", self.err("gate", cid, "merge", "approve", "--by", "joana"))
        self.run_cli("rework", cid, "--reason", "1")
        for n in (2, 3):
            self.run_cli("move", cid, "qa")
            self.run_cli("rework", cid, "--reason", str(n))
        c = F.load(cid)
        self.assertEqual((c["column"], c["refused_at"]), ("blocked", refused))
        self.assertIn("depois da recusa", F.unblock_hint(c))
        self.assertIn("anterior a recusa", self.err("unblock", cid, "--reason", "r", "--pr", PR, "--by", "joana"))
        fake_github.install(self, mergedAt=AFTER)
        self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)

    def test_done_checks_the_refusal_again(self):
        cid = self.waiting_merge()
        fake_github.install(self, mergedAt=BEFORE)
        for args in (("gate", cid, "merge", "approve", "--by", "joana"), ("gate", cid, "release", "suspend"),
                     ("gate", cid, "release", "approve")):
            self.assertEqual(self.run_cli(*args), 0, args)
        c = F.load(cid)
        c["refused_at"] = F.now()
        F.save(c)
        self.assertIn("anterior a recusa", self.err("move", cid, "done"))

    def test_limit_without_refusal_accepts_an_older_merge(self):
        cid = self.at_limit()
        self.assertNotIn("refused_at", F.load(cid))
        fake_github.install(self, mergedAt=BEFORE)
        self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)

    def test_pr_after_the_build_ceiling(self):
        cid = self.at_limit()
        for _ in (1, 2):
            self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
            self.run_cli("move", cid, "qa")
            self.run_cli("rework", cid, "--reason", "de novo")
        self.assert_refused(cid, "--by", "joana")
        self.assertIn("--pr", F.unblock_hint(F.load(cid)))
        self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)
        self.assert_out(cid, "qa", "limite", "joana")


class TestCiAtMergeGate(Blocked):
    def test_draft_pr_does_not_skip_ci(self):
        cid = self.in_review()
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", PR), 0)
        self.run_cli("gate", cid, "merge", "suspend")
        fake = fake_github.install(self)
        self.assertIn("--check ci-pr", self.err("gate", cid, "merge", "approve", "--by", "joana"))
        self.run_cli("evidence", cid, "--check", "ci-pr", "--status", "PASS", "--kind", "ci", "--ref", RUN)
        fake.assert_not_called()
        self.assertEqual(self.run_cli("gate", cid, "merge", "approve", "--by", "joana"), 0)

    def test_only_issue_delivery_asks_for_the_pr(self):
        cid = self.in_review()
        self.run_cli("delivery", cid, "--kind", "issue", "--url", "https://github.com/o/r/issues/1")
        self.run_cli("gate", cid, "merge", "suspend")
        self.assertIn("nenhum PR registrado", self.err("gate", cid, "merge", "approve", "--by", "joana"))


class TestBy(Blocked):
    def test_secret_in_by_is_masked_everywhere(self):
        cid = self.refused_gate("merge")
        self.assertEqual(self.unblock(cid, "--by", f"joana {SECRET}"), 0)
        other = self.open_card()
        self.run_cli("triage", other)
        self.run_cli("gate", other, "implementation", "suspend")
        self.run_cli("gate", other, "implementation", "refuse", "--by", f"joana {SECRET}")
        for path in (F.CARDS / f"{cid}.json", F.CARDS / f"{other}.json", F.TRAIL):
            self.assertNotIn("abc123xyz", path.read_text(encoding="utf-8"))

    def test_by_refused_where_no_person_is_needed(self):
        cid = self.triaged(criteria=())
        for by in ("joana", "builder"):
            self.assert_refused(cid, "--criterion", "c", "--by", by)
        cid = self.ready_approved(("frontend:src/ui/", "backend:src/ui/forms"))
        self.assert_refused(cid, "--by", "qa")


class TestHints(Blocked):
    def test_pr_on_another_destination_shows_the_next_command(self):
        cid = self.triaged(criteria=())
        msg = self.err("unblock", cid, "--reason", "r", "--pr", PR, "--by", "joana")
        self.assertIn(f"unblock {cid} --reason", msg)
        self.assertIn('--criterion "<criterio observavel>"', msg)

    def follow(self, cid, **values):
        """Preenche os campos do comando sugerido e roda."""
        hint = F.unblock_hint(F.load(cid)).split(" (")[0]
        for mark, value in {"<o que mudou>": "resolvido", **values}.items():
            hint = hint.replace(mark, value)
        self.assertNotIn("<", hint)
        args = shlex.split(hint)[2:]
        self.assertEqual(self.run_cli(*args), 0, hint)
        return F.load(cid), args

    def test_title_only(self):
        cid = self.triaged(title=f"usar {FORCE}", criteria=("um", "dois"))
        c, args = self.follow(cid, **{"<titulo corrigido>": "abrir PR"})
        self.assertNotIn("--criterion", args)
        self.assertNotIn("--request", args)
        self.assertEqual(c["criteria"], ["um", "dois"])

    def test_request_only(self):
        cid = self.triaged(request=f"faca {FORCE}", criteria=("um", "dois"))
        c, args = self.follow(cid, **{"<pedido corrigido>": "abra PR"})
        self.assertNotIn("--criterion", args)
        self.assertNotIn("--title", args)
        self.assertEqual(c["criteria"], ["um", "dois"])

    def test_criteria_problem_says_repeat_all(self):
        cid = self.triaged(criteria=("um", f"recusa {FORCE}"))
        self.assertIn("repita um para cada criterio", F.unblock_hint(F.load(cid)))
        c, _ = self.follow(cid, **{"<criterio observavel>": "um"})
        self.assertEqual(c["column"], "backlog")

    def test_vague(self):
        cid = self.triaged(criteria=())
        self.follow(cid, **{"<criterio observavel>": "devolve 400"})

    def test_person_origin(self):
        cid = self.refused_gate("merge")
        self.follow(cid, **{"<pessoa que decidiu>": "joana"})


class TestDone(Blocked):
    def test_dirty_worktree_refuses_done(self):
        cid = self.waiting_merge()
        fake_github.install(self)
        for args in (("gate", cid, "merge", "approve", "--by", "joana"), ("gate", cid, "release", "suspend"),
                     ("gate", cid, "release", "approve")):
            self.assertEqual(self.run_cli(*args), 0, args)
        with mock.patch.object(F, "worktree_changes", return_value=["a.py"]), \
                mock.patch.object(F, "card_worktree", return_value="/wt"), \
                mock.patch.object(F, "in_progress", return_value=False):
            self.assertIn("mudanca pendente: a.py", self.err("move", cid, "done"))
        self.assertEqual(F.load(cid)["column"], "review")
        self.assertEqual(self.run_cli("move", cid, "done"), 0)

    def test_blocked_to_done_with_docs_after_qa(self):
        real = F.config
        patcher = mock.patch.object(F, "config", side_effect=lambda: {**real(), "docs_after_qa": True,
                                                                     "wiki_dir": "openwiki"})
        patcher.start()
        self.addCleanup(patcher.stop)
        cid = self.ready_approved(("backend:src/api/", "docs:openwiki/"))
        self.run_cli("move", cid, "build")
        self.run_cli("move", cid, "qa")
        for n in range(3):
            self.run_cli("rework", cid, "--reason", f"falha {n}")
            if n < 2:
                self.run_cli("move", cid, "qa")
        fake_github.install(self)
        self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)
        self.verified(cid)
        self.assertIn("openwiki-update", self.err("move", cid, "review"))
        ci = ("--status", "PASS", "--kind", "ci", "--ref", RUN)
        for args in (("--actor", "docs", "evidence", cid, "--check", "openwiki-update", "--status", "PASS",
                      "--ref", "commit"),
                     ("move", cid, "review"),
                     ("evidence", cid, "--check", "ci-pr", *ci),
                     ("evidence", cid, "--check", "cross-platform", *ci),
                     ("delivery", cid, "--kind", "pr", "--url", PR),
                     ("gate", cid, "merge", "suspend"), ("gate", cid, "merge", "approve", "--by", "joana"),
                     ("gate", cid, "release", "suspend"), ("gate", cid, "release", "approve"),
                     ("move", cid, "done")):
            self.assertEqual(self.run_cli(*args), 0, args)
        self.assertEqual(json.loads((F.CARDS / f"{cid}.json").read_text(encoding="utf-8"))["column"], "done")


del Blocked  # so a base

if __name__ == "__main__":
    unittest.main()
