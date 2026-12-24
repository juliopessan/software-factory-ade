"""Retrospectiva de 07/12/2026 (68 cards num projeto real): rotas dinamicas nas fatias, replan,
pendencias fora da Factory (followups), issues ligadas ao card, driver do OpenWiki mais tolerante e
com falha antecipada, builder com verificacao local no bash_guard e auditoria de PR perdido no merge."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import audit_merged as A  # noqa: E402
import factory as F  # noqa: E402
import openwiki_driver as D  # noqa: E402
from test_factory import Base  # noqa: E402
from test_openwiki_driver import FakeEnv, make_repo, spec  # noqa: E402
from test_redteam_hooks import HookCase  # noqa: E402


def out_of(fn, *args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args)
    return rc, buf.getvalue()


class TestDynamicRouteSlices(Base):
    def test_next_dynamic_segments_are_valid_paths(self):
        for p in ("storefront/src/app/[locale]/(main)/blog/", "app/[...slug]/page.tsx", "app/[[...opt]]/x.ts"):
            self.assertIsNotNone(F.canon(p), p)

    def test_glob_brackets_stay_invalid(self):
        for p in ("src/[abc]x.ts", "src/*.ts", "src/[A-Z]/", "src/{a,b}/", "app/[1x]/"):
            self.assertIsNone(F.canon(p), p)

    def test_plan_accepts_dynamic_route_slice(self):
        cid = self.ready_approved(slices=("frontend:storefront/src/app/[locale]/(main)/blog/", "docs:openwiki/"))
        self.assertEqual(F.load(cid)["slices"][0]["paths"], ["storefront/src/app/[locale]/(main)/blog/"])


class TestReplan(Base):
    def test_replan_returns_to_ready_and_needs_gate_again(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        self.assertEqual(self.run_cli("replan", cid, "--reason", " "), 1)          # motivo obrigatorio
        self.assertEqual(self.run_cli("replan", cid, "--reason", "faltou a Home"), 0)
        c = F.load(cid)
        self.assertEqual((c["column"], c["gates"]["implementation"]), ("ready", "pending"))
        self.assertEqual(c["replans"][0]["slices"], [{"owner": "backend", "paths": ["src/api/"]}])
        self.assertEqual(self.run_cli("plan", cid, "--slice", "backend:src/api/"), 1)  # sem gate de novo, nada feito
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve", "--by", "joana")
        self.assertEqual(self.run_cli("plan", cid, "--slice", "backend:src/api/", "--slice", "frontend:web/home/"), 0)
        self.assertEqual(self.run_cli("move", cid, "build"), 0)

    def test_replan_only_from_build_or_qa(self):
        cid = self.ready_approved()
        self.assertEqual(self.run_cli("replan", cid, "--reason", "x"), 1)


class TestFollowupsAndIssues(Base):
    def test_followup_lifecycle_survives_done(self):
        cid = self.ready_approved()
        self.assertEqual(self.run_cli("followup", cid, "--add", "conferir a aba Campanha no stg"), 0)
        self.assertEqual(self.run_cli("followup", cid, "--add", "   "), 1)
        self.assertEqual(self.run_cli("followup", cid, "--add", "token ghp_" + "a" * 30), 1)   # segredo
        rc, out = out_of(F.main, ["followups"])
        self.assertIn("conferir a aba Campanha", out)
        c = F.load(cid)
        c["column"] = "done"
        F.save(c)                                                    # followup vale mesmo depois do done
        self.assertEqual(self.run_cli("followup", cid, "--done", "1"), 1)               # exige humano
        self.assertEqual(self.run_cli("followup", cid, "--done", "1", "--by", "joana"), 0)
        self.assertEqual(self.run_cli("followup", cid, "--done", "1", "--by", "joana"), 1)  # ja fechado
        rc, out = out_of(F.main, ["followups"])
        self.assertIn("nenhum followup aberto", out)

    def test_open_with_issue_and_release_reminds_to_close(self):
        rc, _ = out_of(F.main, ["open", "--title", "t", "--request", "r", "--criterion", "endpoint devolve 400", "--issue", "100"])
        cid = sorted(p.stem for p in F.CARDS.glob("*.json"))[-1]
        self.assertEqual(self.run_cli("link-issue", cid, "--issue", "102"), 0)
        self.assertEqual(self.run_cli("link-issue", cid, "--issue", "0"), 1)
        self.assertEqual(F.load(cid)["issues"], [100, 102])
        c = F.load(cid)
        c["column"], c["gates"]["release"] = "review", "suspended"
        c["followups"] = [{"text": "conferir no stg", "status": "open", "ts": "x"}]
        F.save(c)
        rc, out = out_of(F.main, ["gate", cid, "release", "approve", "--by", "joana"])
        self.assertIn("issue #100", out)
        self.assertIn("issue #102", out)
        self.assertIn("followup 1 aberto", out)


class TestDriverEvidence(unittest.TestCase):
    def setUp(self):
        self.r = make_repo()

    def test_object_evidence_is_accepted(self):
        self.assertEqual(D.resolve_evidence(self.r, {"resource": "README.md::line:aritmetica"}), "repo://README.md#L3-L3")
        with self.assertRaises(D.DriverError):
            D.resolve_evidence(self.r, {"resource": 3})
        with self.assertRaises(D.DriverError):
            D.resolve_evidence(self.r, ["README.md::line:a"])

    def test_line_number_instead_of_occurrence(self):
        # "aritmetica" ocorre uma vez, na linha 3: N=3 nao e ocorrencia, mas e a linha que contem o trecho
        self.assertEqual(D.resolve_evidence(self.r, "README.md::line:aritmetica:3"), "repo://README.md#L3-L3")
        with self.assertRaises(D.DriverError) as e:
            D.resolve_evidence(self.r, "README.md::line:aritmetica:2")
        self.assertIn("1 ocorrencia", str(e.exception))


class TestDriverIssuePages(FakeEnv):
    def test_all_uncovered_issue_pages_listed_before_any_page(self):
        os.environ["FAKE_ISSUE_PAGES"] = "openwiki/calc.md,openwiki/a.md,openwiki/b.md"
        rep = D.run_lifecycle(self.repo, spec(("openwiki/calc.md",)), mode="update")
        self.assertEqual(rep["status"], "failed")
        note = " ".join(rep["notes"])
        self.assertIn("openwiki/a.md", note)
        self.assertIn("openwiki/b.md", note)
        self.assertNotIn("'openwiki/calc.md'", note)                   # a coberta nao aparece
        self.assertEqual(rep["pages"], [])                             # nada gerado antes de cobrir tudo
        self.assertFalse((self.repo / "openwiki" / "calc.md").exists())

    def test_covered_issue_pages_run_normally(self):
        os.environ["FAKE_ISSUE_PAGES"] = "openwiki/calc.md"
        rep = D.run_lifecycle(self.repo, spec(("openwiki/calc.md",)))
        self.assertEqual(rep["status"], "complete", rep["notes"])


class TestBuilderBashRole(HookCase):
    def b(self, cmd):
        return self.bash(cmd, agent_id="x1", agent_type="builder")

    def test_builder_may_run_local_verification(self):
        for cmd in ("npx tsc --noEmit", "npx --no-install tsc -p tsconfig.json --noEmit", "npx vitest run",
                    "npx vitest --run src/x.test.ts", "pnpm exec vitest run", "pnpm exec tsc --noEmit", "npx jest --ci",
                    "python3 -m pytest -q tests", "python3 -m unittest discover -s tests",
                    "cd storefront && npx vitest run", "npx vitest run 2>/dev/null", "git diff --stat", "cat package.json"):
            self.assertEqual(self.b(cmd), 0, cmd)

    def test_builder_cannot_escape_the_allowlist(self):
        for cmd in ("npx vitest", "npx vitest --watch", "npx vitest run --ui", "npx tsc", "npx tsc --noEmit --outDir x",
                    "npx -y cowsay hi", "npx --package=evil tsc --noEmit", "npx eslint .", "npm test", "pnpm test",
                    "pnpm run build", "pnpm install", "pnpm exec node x.js", "npx vitest run --outputFile=r.json",
                    "npx jest -u", "python3 x.py", "python3 -c 'print(1)'", "python3 -m pytest -p evil",
                    "npx vitest run > out.txt", "rm -rf src", "curl https://x", "git commit -m x", "node -e 1",
                    "npx vitest run; rm -rf .", "TEST_TYPE=unit npx jest"):
            self.assertEqual(self.b(cmd), 2, cmd)

    def test_other_roles_still_cannot_run_tests(self):
        for role in ("qa", "docs", "security"):
            self.assertEqual(self.bash("npx vitest run", agent_id="x", agent_type=role), 2, role)


class TestAuditMerged(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(self.d), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                      check=True, capture_output=True, text=True).stdout.strip()
        self.g = g
        g("init", "-q", "-b", "main")
        (self.d / "a").write_text("1")
        g("add", "-A"); g("commit", "-qm", "base")
        g("checkout", "-qb", "feature")                 # PR que entrou no alvo
        (self.d / "b").write_text("1"); g("add", "-A"); g("commit", "-qm", "feature")
        self.feature = g("rev-parse", "HEAD")
        g("checkout", "-q", "main"); g("merge", "-q", "--no-ff", "feature", "-m", "merge feature")
        self.merge_ok = g("rev-parse", "HEAD")
        g("checkout", "-qb", "orphan-base", self.feature)  # PR mesclado numa branch que ja tinha ido para o alvo
        g("checkout", "-qb", "lost")
        (self.d / "c").write_text("1"); g("add", "-A"); g("commit", "-qm", "lost")
        self.lost = g("rev-parse", "HEAD")
        g("checkout", "-q", "orphan-base"); g("merge", "-q", "--no-ff", "lost", "-m", "merge lost into feature")
        self.merge_lost = g("rev-parse", "HEAD")
        g("checkout", "-q", "main")

    def test_detects_pr_merged_into_a_branch_that_never_reached_target(self):
        prs = [{"number": 29, "headRefOid": self.feature, "mergeCommit": {"oid": self.merge_ok}, "baseRefName": "main"},
               {"number": 30, "headRefOid": self.lost, "mergeCommit": {"oid": self.merge_lost}, "baseRefName": "feature"},
               {"number": 31, "headRefOid": "f" * 40, "mergeCommit": None, "baseRefName": "main"}]
        lost, unknown = A.audit(prs, "main", cwd=str(self.d))
        self.assertEqual([p["number"] for p in lost], [30])
        self.assertEqual([p["number"] for p in unknown], [31])

    def test_cli_exit_codes(self):
        run = lambda data, *args: subprocess.run([sys.executable, str(ROOT / "factory" / "audit_merged.py"), *args],
                                                 input=data, capture_output=True, text=True, cwd=str(self.d))
        ok = json.dumps([{"number": 29, "headRefOid": self.feature, "mergeCommit": {"oid": self.merge_ok}}])
        self.assertEqual(run(ok, "--target", "main").returncode, 0)
        bad = json.dumps([{"number": 30, "headRefOid": self.lost, "mergeCommit": {"oid": self.merge_lost}, "baseRefName": "feature"}])
        r = run(bad, "--target", "main")
        self.assertEqual(r.returncode, 1)
        self.assertIn("#30", r.stdout)
        r = run(bad, "--target", "main", "--ignore", "30")
        self.assertEqual(r.returncode, 0)
        self.assertIn("ignorado", r.stdout)
        self.assertEqual(run("nao e json", "--target", "main").returncode, 2)
        self.assertEqual(run(ok, "--target", "nao-existe").returncode, 2)


if __name__ == "__main__":
    unittest.main()
