"""FF-013: unblock tira o card de 'blocked' com destino e decisor por origem."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402
from test_factory_ff009 import PR, RUN, Review  # noqa: E402

FORCE = "force-" + "push"
SECRET = "tok" + "en: abc123xyz"


class Blocked(Review):
    def unblock(self, cid, *args):
        return self.run_cli("unblock", cid, "--reason", "resolvido", *args)

    def triaged(self, **campos):
        cid = self.open_card(**campos)
        self.run_cli("triage", cid)
        self.assertEqual(F.load(cid)["column"], "blocked")
        return cid

    def in_qa(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        self.run_cli("move", cid, "qa")
        return cid

    def at_limit(self):
        cid = self.in_qa()
        self.run_cli("--actor", "qa", "evidence", cid, "--check", "bug", "--status", "FAIL")
        for n in range(3):
            self.run_cli("rework", cid, "--reason", f"falha {n}")
            if n < 2:
                self.run_cli("move", cid, "qa")
        self.assertEqual(F.load(cid)["column"], "blocked")
        return cid

    def refused_gate(self, name):
        cid = self.in_review()
        self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", PR)
        self.run_cli("gate", cid, name, "suspend")
        self.run_cli("gate", cid, name, "refuse", "--by", "joana")
        self.assertEqual(F.load(cid)["column"], "blocked")
        return cid

    def stored(self, cid):
        return (F.CARDS / f"{cid}.json").read_bytes(), F.TRAIL.read_bytes()

    def assert_refused(self, cid, *args):
        before = self.stored(cid)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.unblock(cid, *args), 1, args)
        self.assertEqual(self.stored(cid), before)

    def assert_out(self, cid, column, origin, by):
        c = F.load(cid)
        self.assertEqual((c["column"], c["blocked_reason"]), (column, None))
        h = c["unblocks"][-1]
        self.assertEqual((h["origin"], h["to"], h["by"], h["reason"]), (origin, column, by, "resolvido"))
        last = json.loads(F._trail_lines()[-1])
        self.assertEqual((last["event"], last["actor"]), ("unblocked", by))
        self.assertEqual(last["detail"], f"{origin}->{column}: resolvido")
        self.assertTrue(F.verify_trail()["ok"])
        return c


class TestOrigins(Blocked):
    def test_vague_needs_criterion_and_goes_to_triage(self):
        cid = self.triaged(criteria=())
        self.assert_refused(cid)
        self.assert_refused(cid, "--request", "outro")
        self.assertEqual(self.unblock(cid, "--criterion", "devolve 400"), 0)
        self.assert_out(cid, "backlog", "vago", "chief-of-staff")
        self.run_cli("triage", cid)
        self.assertEqual(F.load(cid)["column"], "ready")

    def test_secret_requires_every_removed_field(self):
        cid = self.triaged(title=SECRET, request=SECRET)
        self.assert_refused(cid, "--request", "use o cofre")
        self.assert_refused(cid, "--title", "cofre", "--request", SECRET)
        self.assert_refused(cid, "--title", "cofre", "--request", "gh" + "p_" + "a" * 24)
        self.assertEqual(self.unblock(cid, "--title", "cofre", "--request", "use o cofre"), 0)
        c = self.assert_out(cid, "backlog", "segredo", "chief-of-staff")
        self.assertFalse(c["secret_removed"])
        self.assertNotIn("abc123", json.dumps(c))

    def test_forbidden_term_in_a_criterion_returns_after_rewrite(self):
        cid = self.triaged(criteria=(f"recusa {FORCE}",))
        self.assert_refused(cid)
        self.assert_refused(cid, "--criterion", f"ainda cita {FORCE}")
        self.assertEqual(self.unblock(cid, "--criterion", "pedido proibido nao volta"), 0)
        c = self.assert_out(cid, "backlog", "force-push", "chief-of-staff")
        self.assertEqual(c["unblocks"][0]["previous"]["criteria"], [f"recusa {FORCE}"])

    def test_overlapping_slices_free_twice_then_person(self):
        cid = self.ready_approved(("frontend:src/ui/", "backend:src/ui/forms"))
        for n in range(3):
            if n == 2:
                self.assert_refused(cid)
                self.assert_refused(cid, "--by", "architect")
                self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
            else:
                self.assertEqual(self.unblock(cid), 0)
            c = self.assert_out(cid, "ready", "fatias", "joana" if n == 2 else "chief-of-staff")
            self.assertEqual((c["slices"], c["gates"]["implementation"]), ([], "approved"))
            self.run_cli("plan", cid, "--slice", "frontend:src/ui/", "--slice", "backend:src/ui/forms")

    def test_refused_implementation_needs_person(self):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "refuse", "--by", "joana")
        for by in ((), ("--by", "chief-of-staff"), ("--by", "backend-2"), ("--by", "Chief Of Staff")):
            self.assert_refused(cid, *by)
        self.assert_refused(cid, "--by", "joana", "--request", "outro")
        self.assert_refused(cid, "--by", "joana", "--pr", PR)
        self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
        c = self.assert_out(cid, "ready", "gate-implementation", "joana")
        self.assertEqual(c["gates"]["implementation"], "pending")

    def test_refused_merge_and_release_go_to_build(self):
        for name in ("merge", "release"):
            with self.subTest(gate=name):
                cid = self.refused_gate(name)
                evidence = F.load(cid)["evidence"]
                self.assert_refused(cid)
                self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
                c = self.assert_out(cid, "build", f"gate-{name}", "joana")
                self.assertEqual((c["gates"]["merge"], c["gates"]["release"], c["gates"]["implementation"]),
                                 ("pending", "pending", "approved"))
                self.assertEqual((c["evidence"], c["evidence_since"]), (evidence, len(evidence)))
                self.assertTrue(c["slices"])
                F.save({**c, "column": "done"})  # libera o caminho para a proxima volta

    def test_unknown_reason_of_old_card_goes_to_ready_by_person(self):
        cid = self.open_card()
        c = F.load(cid)
        c.update(column="blocked", blocked_reason="motivo antigo")
        del c["followups"]
        F.save(c)
        self.assert_refused(cid)
        self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
        self.assert_out(cid, "ready", "desconhecida", "joana")

    def test_only_blocked_cards_and_only_chief(self):
        cid = self.open_card()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.unblock(cid), 1)
        cid = self.triaged(criteria=())
        self.assertEqual(self.run_cli("--actor", "qa", "unblock", cid, "--reason", "x", "--criterion", "c"), 1)
        self.assertEqual(self.run_cli("unblock", cid, "--reason", " ", "--criterion", "c"), 1)

    def test_next_step_and_session_start_show_the_command(self):
        cid = self.triaged(criteria=())
        hint = F.next_step(F.load(cid))
        self.assertIn(f"unblock {cid} --reason", hint)
        self.assertIn("--criterion", hint)
        self.assertNotIn("--by", hint)
        env = dict(os.environ, FACTORY_HOME=str(F.ROOT))
        r = subprocess.run([sys.executable, str(ROOT / ".claude" / "hooks" / "session_start.py")],
                           input="{}", capture_output=True, text=True, env=env)
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"unblock {cid} --reason", ctx)

    def test_strict_subagent_cannot_unblock(self):
        payload = {"tool_name": "Bash", "agent_id": "a", "agent_type": "backend",
                   "tool_input": {"command": "python3 factory/factory.py unblock FF-001 --reason x --by joana"}}
        r = subprocess.run([sys.executable, str(ROOT / ".claude" / "hooks" / "bash_guard.py")],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env=dict(os.environ, CLAUDE_PROJECT_DIR=str(ROOT)))
        self.assertEqual(r.returncode, 2, r.stderr)


class TestOneAttempt(Blocked):
    def test_limit_needs_person_and_gives_one_attempt_twice(self):
        cid = self.at_limit()
        self.assertIn("--by", F.next_step(F.load(cid)))
        self.assert_refused(cid)
        self.assert_refused(cid, "--by", "builder")
        for n in (1, 2):
            self.assertEqual(self.unblock(cid, "--by", "joana"), 0)
            c = self.assert_out(cid, "build", "limite", "joana")
            self.assertEqual(c["attempts"], 2 + n)
            self.assertEqual([e["status"] for e in F.effective(c)], ["FAIL"])
            self.run_cli("move", cid, "qa")
            self.run_cli("rework", cid, "--reason", "de novo")
            self.assertEqual(F.load(cid)["column"], "blocked")
        self.assertIn("card novo", F.next_step(F.load(cid)))
        self.assert_refused(cid, "--by", "joana")

    def test_replan_does_not_give_free_corrections(self):
        cid = self.at_limit()
        self.unblock(cid, "--by", "joana")
        # em build o replan segue livre: nada foi verificado de novo
        self.assertEqual(self.run_cli("replan", cid, "--reason", "faltou fatia"), 0)
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve")
        self.run_cli("plan", cid, "--slice", "backend:src/api/")
        self.run_cli("move", cid, "build")
        self.run_cli("move", cid, "qa")
        self.assertIn("use rework", self.err("replan", cid, "--reason", "outra volta"))
        self.assertEqual(F.load(cid)["column"], "qa")

    def test_replan_in_qa_after_the_limit_is_refused_even_without_fail(self):
        cid = self.in_qa()
        for n in range(3):
            self.run_cli("rework", cid, "--reason", f"falha {n}")
            if n < 2:
                self.run_cli("move", cid, "qa")
        self.unblock(cid, "--by", "joana")
        self.run_cli("move", cid, "qa")
        self.assertIn("use rework", self.err("replan", cid, "--reason", "outra volta"))

    def test_replan_in_qa_before_the_limit_stays(self):
        cid = self.in_qa()
        self.run_cli("--actor", "qa", "evidence", cid, "--check", "bug", "--status", "FAIL")
        self.assertEqual(self.run_cli("replan", cid, "--reason", "faltou fatia"), 0)


class TestMergedPr(Blocked):
    def test_refused_merge_with_pr_of_another_card_or_login(self):
        cid = self.refused_gate("merge")
        self.assert_refused(cid, "--pr", PR)
        self.assert_refused(cid, "--pr", PR, "--by", "maria")
        for campos in ({"state": "OPEN", "mergedBy": None}, {"headRefName": "factory/FF-999"}):
            fake_github.install(self, **campos)
            self.assert_refused(cid, "--pr", PR, "--by", "joana")

    def test_blocked_by_limit_reaches_done(self):
        cid = self.at_limit()
        total = len(F.load(cid)["evidence"])
        self.assertEqual(self.unblock(cid, "--pr", PR, "--by", "joana"), 0)
        c = self.assert_out(cid, "qa", "limite", "joana")
        self.assertEqual((c["qa_since"], c["delivery_since"], c["attempts"]), (total, len(c["delivery"]), 3))
        self.assertEqual(c["unblocks"][-1]["pr"], PR)
        self.verified(cid)
        self.assertIn("bug", self.err("move", cid, "review"))  # FAIL vigente ate o QA refazer
        self.run_cli("--actor", "qa", "evidence", cid, "--check", "bug", "--status", "PASS", "--ref", "commit")
        for args in (("move", cid, "review"),
                     ("evidence", cid, "--check", "ci-pr", "--status", "PASS", "--kind", "ci", "--ref", RUN),
                     ("evidence", cid, "--check", "cross-platform", "--status", "PASS", "--kind", "ci", "--ref", RUN),
                     ("delivery", cid, "--kind", "pr", "--url", PR),
                     ("gate", cid, "merge", "suspend"), ("gate", cid, "merge", "approve", "--by", "joana"),
                     ("gate", cid, "release", "suspend"), ("gate", cid, "release", "approve"),
                     ("move", cid, "done")):
            self.assertEqual(self.run_cli(*args), 0, args)
        self.assertEqual(F.load(cid)["column"], "done")


class TestDispatch(Blocked):
    def test_unblocked_opens_a_new_round(self):
        cid = self.triaged(criteria=())
        F.DISPATCH.write_text(json.dumps({"agent_type": "qa", "event": "stop", "ts": "2000-01-01T00:00:00+00:00"}))
        with mock.patch.object(F, "now", return_value="1999-01-01T00:00:00+00:00"):
            F.trail(cid, "chief-of-staff", "opened")
        self.assertIsNone(F.dispatch_warning(cid, "qa"))
        self.unblock(cid, "--criterion", "c")
        self.assertIsNotNone(F.dispatch_warning(cid, "qa"))


del Review  # so a base; os testes dela rodam no proprio modulo

if __name__ == "__main__":
    unittest.main()
