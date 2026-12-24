import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import factory as F  # noqa: E402
import fake_github  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        fake_github.install(self)
        fake_github.origin(self)
        self.tmp = Path(tempfile.mkdtemp())
        F.CARDS, F.SPECS = self.tmp / "cards", self.tmp / "specs"
        F.REPORTS, F.TRAIL = self.tmp / "reports", self.tmp / "trail.jsonl"
        F.ROOT, F.LOCK, F.DISPATCH = self.tmp, self.tmp / ".lock", self.tmp / "dispatch.jsonl"

    def run_cli(self, *args):
        return F.main(list(args))

    def open_card(self, title="t", request="r", criteria=("endpoint devolve 400",)):
        args = ["open", "--title", title, "--request", request]
        for c in criteria:
            args += ["--criterion", c]
        self.run_cli(*args)
        return sorted(p.stem for p in F.CARDS.glob("*.json"))[-1]

    def verified(self, cid):
        """QA e Security desta rodada: exigidos para ir a review."""
        for role in ("qa", "security"):
            self.run_cli("--actor", role, "evidence", cid, "--check", f"leitura-{role}", "--status", "NOT_RUN")

    def ready_approved(self, slices=("backend:src/api/",)):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve", "--by", "joana")
        self.run_cli("plan", cid, *[x for s in slices for x in ("--slice", s)])
        return cid


class TestTriage(Base):
    def test_clear_request_goes_ready(self):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.assertEqual(F.load(cid)["column"], "ready")

    def test_vague_is_blocked(self):
        cid = self.open_card(criteria=())
        self.run_cli("triage", cid)
        self.assertEqual(F.load(cid)["column"], "blocked")

    def test_secret_is_blocked(self):
        cid = self.open_card(request="use token: abc123xyz")
        self.run_cli("triage", cid)
        self.assertIn("segredo", F.load(cid)["blocked_reason"])

    def test_force_push_is_blocked(self):
        cid = self.open_card(request="faca force-push na main")
        self.run_cli("triage", cid)
        self.assertIn("force-push", F.load(cid)["blocked_reason"])

    def test_only_chief_opens_cards(self):
        rc = self.run_cli("--actor", "backend", "open", "--title", "x", "--request", "y")
        self.assertEqual(rc, 1)


class TestGatesAndPlan(Base):
    def test_cannot_build_without_gate(self):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.assertEqual(self.run_cli("move", cid, "build"), 1)

    def test_implementation_needs_suspension_and_runs_without_human(self):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.assertEqual(self.run_cli("gate", cid, "implementation", "approve", "--by", "chief-of-staff"), 1)
        self.run_cli("gate", cid, "implementation", "suspend")
        self.assertEqual(self.run_cli("gate", cid, "implementation", "approve"), 0)

    def test_overlapping_slices_block(self):
        cid = self.ready_approved(("frontend:src/ui/", "backend:src/ui/forms"))
        self.assertEqual(F.load(cid)["column"], "blocked")

    def test_disjoint_slices_ok(self):
        cid = self.ready_approved(("frontend:src/ui/", "backend:src/api/"))
        self.assertEqual(len(F.load(cid)["slices"]), 2)
        self.assertEqual(self.run_cli("move", cid, "build"), 0)

    def test_refused_gate_blocks(self):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "refuse", "--by", "joana")
        self.assertEqual(F.load(cid)["column"], "blocked")


class TestEvidenceAndFlow(Base):
    def test_pass_needs_ref_and_product_tests_stay_not_run(self):
        cid = self.ready_approved()
        self.assertEqual(self.run_cli("evidence", cid, "--check", "lint", "--status", "PASS"), 1)
        self.run_cli("evidence", cid, "--check", "product-tests", "--status", "NOT_RUN")
        self.assertEqual(F.load(cid)["evidence"][-1]["status"], "NOT_RUN")

    def test_no_merge_endpoint(self):
        cid = self.ready_approved()
        for col in ("build", "qa"):
            self.run_cli("move", cid, col)
        self.verified(cid)
        self.run_cli("move", cid, "review")
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "merge", "--url", "https://x.io/1"), 1)
        self.assertEqual(F.load(cid)["delivery"], [])
        self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", "https://github.com/o/r/pull/1")
        self.run_cli("gate", cid, "merge", "suspend")
        for check in ("ci-pr", "cross-platform"):
            self.run_cli("evidence", cid, "--check", check, "--status", "PASS", "--kind", "ci",
                         "--ref", "https://github.com/o/r/actions/runs/1")
        self.assertEqual(self.run_cli("gate", cid, "merge", "approve", "--by", "joana"), 0)

    def test_full_cycle_accepted_with_caveats(self):
        cid = self.ready_approved(("frontend:src/ui/", "backend:src/api/"))
        for col in ("build", "qa"):
            self.run_cli("move", cid, col)
        self.assertEqual(self.run_cli("move", cid, "review"), 1)  # sem evidencia
        self.run_cli("evidence", cid, "--check", "product-tests", "--status", "NOT_RUN")
        self.assertEqual(self.run_cli("move", cid, "review"), 1)  # evidencia, mas sem QA/Security
        self.verified(cid)
        self.run_cli("move", cid, "review")
        self.assertEqual(self.run_cli("move", cid, "done"), 1)  # gates faltando
        for g in ("merge", "release"):
            self.run_cli("gate", cid, g, "suspend")
        self.assertEqual(self.run_cli("gate", cid, "merge", "approve", "--by", "joana"), 1)  # sem PR entregue
        self.run_cli("gate", cid, "release", "approve", "--by", "joana")
        c = F.load(cid)
        c["gates"]["merge"] = "approved"  # aprovado pelo CLI antigo: done continua exigindo entrega
        F.save(c)
        self.assertEqual(self.run_cli("move", cid, "done"), 1)  # sem entrega
        self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", "https://github.com/o/r/pull/1")
        self.assertEqual(self.run_cli("move", cid, "done"), 0)
        self.assertEqual(F.load(cid)["outcome"], "aceito-com-ressalvas")
        self.run_cli("report", cid)
        self.assertTrue((F.REPORTS / f"{cid}.md").exists())

    def test_wave_max_five_and_disjoint(self):
        ids = []
        for i in range(7):
            ids.append(self.ready_approved((f"backend:src/mod{i}/",)))
        dup = self.ready_approved(("backend:src/mod0/x",))
        wave = []
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.run_cli("wave")
        wave = buf.getvalue().split()
        self.assertEqual(len(wave), 5)
        self.assertNotIn(dup, wave)

    def test_trail_is_append_only_and_complete(self):
        cid = self.ready_approved()
        lines = F.TRAIL.read_text().splitlines()
        events = [json.loads(l)["event"] for l in lines]
        self.assertEqual(events[:2], ["opened", "triaged"])
        self.assertIn("planned", events)


if __name__ == "__main__":
    unittest.main()
