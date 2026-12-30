"""Prova por criterio: comportamento so vale executado (CI no commit visto pelo QA, ou pessoa)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_results as R  # noqa: E402
import factory as F  # noqa: E402
import fake_github  # noqa: E402

RUN = "https://github.com/o/r/actions/runs/42"
VIDEO = "https://example.com/gravacao.mp4"
SHA = fake_github.SHA
T1, T2 = "tests/test_a.py::TestA.test_um", "apps/web/src/A.test.tsx::A > dois"


def logged(tests):
    """Log de um job, com data em cada linha como o GitHub entrega."""
    with contextlib.redirect_stdout(io.StringIO()) as out:
        R.publish(tests)
    return "".join(f"2026-12-30T13:00:00.0000000Z {x}\n" for x in ["ok", *out.getvalue().splitlines(), "fim"]).encode()


def results(**status):
    """results(um="passed", dois="failed") -> lista de testes do CI."""
    ids = {"um": T1, "dois": T2}
    return [{"id": ids[k], "status": s} for k, s in status.items()]


class ProofCase(unittest.TestCase):
    def setUp(self):
        fake_github.install(self, proof=True)
        fake_github.origin(self)
        self.tmp = Path(tempfile.mkdtemp())
        paths = {"ROOT": self.tmp, "CARDS": self.tmp / "cards", "SPECS": self.tmp / "specs", "REPORTS": self.tmp / "reports",
                 "TRAIL": self.tmp / "trail.jsonl", "LOCK": self.tmp / ".lock", "DISPATCH": self.tmp / "dispatch.jsonl"}
        for name, value in paths.items():
            self.patch(F, name, value)
        self.jobs = [{"id": 6, "name": "travas", "conclusion": "success"}, {"id": 7, "name": "factory-tests", "conclusion": "success"}]
        self.run = {"path": F.CI_WORKFLOW, "head_repository": {"id": 1}, "repository": {"id": 1}, "head_sha": SHA,
                    "status": "completed", "conclusion": "success"}
        self.logs = {7: logged(results(um="passed", dois="passed"))}
        self.patch(F.shutil, "which", lambda name: "/usr/bin/gh")
        self.patch(F, "_rest_get", lambda gh, path: {"jobs": self.jobs} if "/jobs" in path else self.run)
        self.patch(F, "_rest_bytes", lambda gh, path: self.logs[int(path.split("/")[-2])])

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def cli(self, *args):
        """(rc, saida) do CLI."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = F.main(list(args))
        return rc, out.getvalue()

    def ok(self, *args):
        rc, out = self.cli(*args)
        self.assertEqual(rc, 0, out)
        return out

    def refused(self, *args):
        """Recusa que nao grava nada no card. Devolve a mensagem."""
        before = {p.name: p.read_bytes() for p in F.CARDS.glob("*.json")}
        rc, out = self.cli(*args)
        self.assertEqual(rc, 1, out)
        self.assertEqual({p.name: p.read_bytes() for p in F.CARDS.glob("*.json")}, before)
        return out

    def in_qa(self, *criteria, legacy=False):
        cid = self.ok("open", "--title", "t", "--request", "r",
                      *[x for c in criteria for x in ("--criterion", c)]).splitlines()[0]
        if legacy:
            card = F.load(cid)
            del card["proof_rule"]
            F.save(card)
        self.ok("triage", cid)
        self.ok("gate", cid, "implementation", "suspend")
        self.ok("gate", cid, "implementation", "approve")
        self.ok("plan", cid, "--slice", "backend:src/api/")
        self.ok("move", cid, "build")
        self.ok("move", cid, "qa")
        return cid

    def report(self, cid, role, checks=(), findings=()):
        return self.cli("ingest", cid, "--json", json.dumps(
            {"card": cid, "role": role, "checks": list(checks), "findings": list(findings)}))

    def qa(self, cid, *checks, findings=()):
        rc, out = self.report(cid, "qa", checks, findings)
        self.assertEqual(rc, 0, out)

    def security(self, cid, findings=()):
        rc, out = self.report(cid, "security", [{"check": "segredos", "status": "PASS", "ref": "commit " + SHA[:12]}], findings)
        self.assertEqual(rc, 0, out)

    def row(self, cid, crit):
        return F.criterion_row(F.load(cid), crit)


class TestCriterionGate(ProofCase):
    def test_reading_never_proves_behaviour(self):
        cid = self.in_qa("devolve 400")
        for check in ({"check": "c1", "ref": "commit " + SHA[:12]}, {"check": "c1-devolve-400", "ref": "commit " + SHA[:12]},
                      {"check": "outro nome", "criterion": "c1", "ref": "commit " + SHA[:12]},
                      {"check": "c1", "kind": "ci", "ref": RUN}):
            self.qa(cid, dict(check, status="PASS"))
            self.assertEqual(self.row(cid, "c1")["status"], "NOT_RUN", check)
            self.assertEqual(self.row(cid, "c1")["check"], "c1")
        self.qa(cid, {"check": "criterio atendido", "status": "PASS", "ref": "commit " + SHA[:12]})
        self.assertEqual(F.load(cid)["evidence"][-1]["status"], "NOT_RUN")

    def test_review_lists_each_missing_criterion(self):
        cid = self.in_qa("um", "dois", "tres")
        self.qa(cid, {"check": "c1", "status": "NOT_RUN", "tests": [T1]}, {"check": "c2", "status": "NOT_RUN", "note": "sem teste"})
        self.security(cid)
        self.ok("prove", cid, "--run", RUN)
        out = self.refused("move", cid, "review")
        self.assertNotIn("c1:", out)
        self.assertIn("c2: sem teste", out)
        self.assertIn("c3: sem registro", out)

    def test_all_proved_reaches_review_and_accepted(self):
        cid = self.in_qa("um", "[leitura:escopo] nao muda a API")
        self.qa(cid, {"check": "c1", "status": "NOT_RUN", "tests": [T1, T2]},
                {"check": "c2", "status": "PASS", "ref": "commit " + SHA[:12]},
                {"check": "product-tests", "status": "PASS", "kind": "ci", "ref": RUN})
        self.security(cid)
        self.ok("prove", cid, "--run", RUN)
        self.ok("move", cid, "review")
        card = F.load(cid)
        self.assertEqual(F.outcome(card), "aceito")
        self.ok("report", cid)
        self.assertIn("\n\n## Prova por criterio\n- c1 (execucao): provado no CI\n- c2 (escopo): conferido por leitura\n\n## Evidencia\n",
                      (F.REPORTS / f"{cid}.md").read_text(encoding="utf-8"))

    def test_reading_criterion_needs_the_commit_seen_by_qa(self):
        cid = self.in_qa("um", "[leitura:documento] README cita o comando")
        for check in ({"ref": "commit " + "b" * 12}, {"ref": "README.md:10"}, {"kind": "ci", "ref": RUN}, {"tests": [T1], "ref": SHA}):
            rc, out = self.report(cid, "qa", [dict({"check": "c2", "status": "PASS"}, **check)])
            self.assertEqual(rc, 1, check)
        self.assertIsNone(self.row(cid, "c2"))

    def test_rework_expires_the_proof(self):
        cid = self.in_qa("um")
        self.qa(cid, {"check": "c1", "status": "NOT_RUN", "tests": [T1]})
        self.ok("prove", cid, "--run", RUN)
        self.ok("rework", cid, "--reason", "mudar")
        self.ok("move", cid, "qa")
        self.assertFalse(F.criterion_state(F.load(cid), "c1")[0])
        self.assertIn("registre antes o relatorio", self.refused("prove", cid, "--run", RUN))

    def test_only_qa_registers_criteria_and_only_known_ones(self):
        cid = self.in_qa("um")
        for role, check in (("security", {"check": "c1"}), ("qa", {"check": "x", "criterion": "c9"}),
                            ("qa", {"check": "lint", "tests": [T1]})):
            rc, _ = self.report(cid, role, [dict(check, status="NOT_RUN")])
            self.assertEqual(rc, 1, (role, check))
        self.refused("evidence", cid, "--check", "c1", "--status", "PASS", "--kind", "ci", "--ref", RUN)
        rc, _ = self.report(cid, "qa", [{"check": "c1", "status": "NOT_RUN"}] * 2)
        self.assertEqual(rc, 1)

    def test_legacy_card_finishes_under_the_old_rules(self):
        cid = self.in_qa("um", legacy=True)
        self.qa(cid, {"check": "c1", "status": "PASS", "ref": "commit " + SHA[:12]})
        self.assertEqual(F.load(cid)["evidence"][-1]["status"], "PASS")
        self.security(cid)
        self.assertIn("anterior a regra", self.refused("prove", cid, "--run", RUN))
        self.ok("move", cid, "review")

    def test_ff010_report_no_longer_reaches_review(self):
        """FF-010 (29/12/2026): nove criterios de tela e cor aprovados lendo o codigo, com o CI verde."""
        texts = ("card anda uma coluna por vez", "rework volta com outra cor", "reduced-motion troca sem mover",
                 "leitor de tela anuncia a mudanca", "abrir o quadro nao anima", "dois cards juntos nao se cobrem",
                 "card bloqueado treme uma vez", "tema escuro com contraste 4.5", "sem quadro nao quebra a tela")
        cid = self.in_qa(*texts)
        self.qa(cid, *[{"check": f"c{n}", "status": "PASS", "kind": "read", "ref": "commit " + SHA[:12]} for n in range(1, 10)],
                {"check": "product-tests", "status": "PASS", "kind": "ci", "ref": RUN})
        self.security(cid)
        out = self.refused("move", cid, "review")
        for n in range(1, 10):
            self.assertIn(f"c{n}: ", out)


class TestCriterionTypes(ProofCase):
    def test_reading_type_is_a_closed_list(self):
        for text in ("[leitura:tela] botao azul", "[leitura] x", "[leitura:escopo]", "[Leitura:escopo] x", "[ leitura:cor ] x"):
            self.assertIn("tipo de criterio invalido", self.refused("open", "--title", "t", "--request", "r", "--criterion", text))
        cid = self.ok("open", "--title", "t", "--request", "r", "--criterion", "um", "--criterion", "[leitura:configuracao] x").splitlines()[0]
        self.assertEqual(F.criteria_of(F.load(cid)), {"c1": "execucao", "c2": "configuracao"})

    def test_code_card_needs_an_execution_criterion(self):
        cid = self.ok("open", "--title", "t", "--request", "r", "--criterion", "[leitura:escopo] nada muda").splitlines()[0]
        self.ok("triage", cid)
        self.ok("gate", cid, "implementation", "suspend")
        self.ok("gate", cid, "implementation", "approve")
        for path in ("backend:src/api/", "backend:apps/web/src/", "backend:factory/factory.py"):
            self.assertIn("ao menos um criterio de execucao", self.refused("plan", cid, "--slice", path))
        self.ok("plan", cid, "--slice", "docs:docs/")


class TestProveByCi(ProofCase):
    def setUp(self):
        super().setUp()
        self.cid = self.in_qa("um")
        self.qa(self.cid, {"check": "c1", "status": "NOT_RUN", "tests": [T1, T2]})

    def prove(self):
        self.ok("prove", self.cid, "--run", RUN)
        return self.row(self.cid, "c1")

    def test_pass_needs_every_cited_test_passed(self):
        row = self.prove()
        self.assertEqual((row["status"], row["kind"], row["ref"], row["proof"]), ("PASS", "ci", RUN, "ci"))

    def test_failed_test_is_fail_and_the_rest_is_not_run(self):
        self.run["conclusion"] = "failure"
        for tests, status, note in ((results(um="passed", dois="failed"), "FAIL", "falhou"),
                                    (results(um="passed", dois="skipped"), "NOT_RUN", "pulado"),
                                    (results(um="passed"), "NOT_RUN", "inexistente"),
                                    (results(um="passed", dois="passed") * 2, "NOT_RUN", "repetido")):
            self.logs[7] = logged(tests)
            row = self.prove()
            self.assertEqual(row["status"], status, tests)
            self.assertIn(note, row["note"])

    def test_wrong_execution_is_refused_and_nothing_is_written(self):
        for url in ("https://example.com/run/1", "https://github.com/o/r/pull/1", "https://github.com/x/r/actions/runs/42",
                    RUN + "?x=1", "http://github.com/o/r/actions/runs/42"):
            self.refused("prove", self.cid, "--run", url)
        good = dict(self.run)
        for field, value in (("head_sha", "b" * 40), ("path", ".github/workflows/post-merge.yml"), ("status", "in_progress"),
                             ("conclusion", "cancelled"), ("head_repository", {"id": 2}), ("head_repository", None)):
            self.run = dict(good, **{field: value})
            self.refused("prove", self.cid, "--run", RUN)

    def test_missing_or_broken_results_are_refused(self):
        good = self.jobs[1]
        for jobs in ([], self.jobs[:1], [dict(good, conclusion="skipped")], [dict(good, conclusion="cancelled")], [{"id": 7}]):
            self.jobs = jobs
            self.refused("prove", self.cid, "--run", RUN)
        self.jobs, whole = [good], self.logs[7]
        with mock.patch.object(R, "CHUNK", 40):
            chunks = logged(results(um="passed", dois="passed"))
        for log in (b"", b"sem resultado", whole * 2, whole.replace(b":v1:1/1:", b":v1:1/2:"), chunks.replace(b"v1:2/", b"v0:2/"),
                    b"test-results:v1:1/1:QUJD\n", logged([{"id": T1}]), logged("x"), logged([{"id": T1, "status": "ok"}])):
            self.logs[7] = log
            self.refused("prove", self.cid, "--run", RUN)
        self.logs[7] = whole
        with mock.patch.object(R, "MAX_BYTES", 10):
            self.refused("prove", self.cid, "--run", RUN)
        with mock.patch.object(F, "_rest_get", side_effect=F.FactoryError("sem resposta")):
            self.refused("prove", self.cid, "--run", RUN)
        with mock.patch.object(F.shutil, "which", return_value=None):
            self.refused("prove", self.cid, "--run", RUN)

    def test_results_of_both_jobs_are_joined(self):
        self.jobs.append({"id": 8, "name": "product-tests", "conclusion": "failure"})
        with mock.patch.object(R, "CHUNK", 10):  # em varias linhas
            self.logs = {7: logged(results(um="passed")), 8: logged(results(dois="passed"))}
        self.assertEqual(self.prove()["status"], "PASS")

    def test_objection_holds_the_card_even_with_green_tests(self):
        found = [{"severity": "medium", "where": "a.py:1", "text": "com lista vazia quebra", "criterion": "c1"}]
        self.qa(self.cid, {"check": "c1", "status": "NOT_RUN", "tests": [T1]}, findings=found)
        row = self.prove()
        self.assertEqual(row["status"], "NOT_RUN")
        self.assertIn("com lista vazia quebra", row["note"])
        self.security(self.cid)
        self.assertIn("com lista vazia quebra", self.refused("move", self.cid, "review"))
        self.assertIn("excecao", self.refused("prove", self.cid, "--criterion", "c1", "--by", "joana", "--reason", "vi", "--ref", VIDEO))

    def test_later_objection_revokes_the_proof_until_withdrawn(self):
        self.assertEqual(self.prove()["status"], "PASS")
        self.security(self.cid, [{"severity": "high", "text": "aceita texto sem limite", "criterion": "c1"}])
        self.assertEqual(self.row(self.cid, "c1")["status"], "NOT_RUN")
        self.assertEqual(self.prove()["status"], "NOT_RUN")
        self.security(self.cid)
        self.assertEqual(self.prove()["status"], "PASS")
        self.assertEqual([e["status"] for e in F.effective(F.load(self.cid)) if e["check"] == "c1"], ["PASS"])

    def test_green_test_does_not_undo_a_fail_seen_by_qa(self):
        self.qa(self.cid, {"check": "c1", "status": "FAIL", "tests": [T1], "note": "devolve 500"})
        self.refused("prove", self.cid, "--run", RUN)
        self.refused("prove", self.cid, "--criterion", "c1", "--waive", "--by", "joana", "--reason", "aceito")

    def test_only_chief_and_only_in_qa(self):
        self.refused("--actor", "qa", "prove", self.cid, "--run", RUN)
        self.refused("prove", self.cid)
        self.refused("prove", self.cid, "--run", RUN, "--criterion", "c1")
        self.ok("rework", self.cid, "--reason", "x")
        self.refused("prove", self.cid, "--run", RUN)


class TestProveByPerson(ProofCase):
    def setUp(self):
        super().setUp()
        self.cid = self.in_qa("um")
        self.qa(self.cid, {"check": "c1", "status": "NOT_RUN"})
        self.security(self.cid)

    def person(self, *extra, by="joana", reason="vi o movimento"):
        return ("prove", self.cid, "--criterion", "c1", *(("--by", by) if by else ()),
                *(("--reason", reason) if reason else ()), *extra)

    def test_confirmation_needs_person_reason_and_recording(self):
        for args in (self.person("--ref", VIDEO, by=None), self.person("--ref", VIDEO, by="qa"),
                     self.person("--ref", VIDEO, by="chief-of-staff"), self.person("--ref", VIDEO, reason=None),
                     self.person("--ref", VIDEO, reason=" "), self.person(), self.person("--ref", "minha palavra")):
            self.refused(*args)
        self.ok(*self.person("--ref", VIDEO))
        row = self.row(self.cid, "c1")
        self.assertEqual((row["status"], row["kind"], row["confirmed_by"]), ("PASS", "observed", "joana"))
        self.ok("move", self.cid, "review")

    def test_waiver_stays_not_run_and_opens_a_followup(self):
        for args in (self.person("--waive", by=None), self.person("--waive", by="builder"), self.person("--waive", reason=None),
                     self.person("--waive", "--ref", VIDEO)):
            self.refused(*args)
        self.ok(*self.person("--waive", reason="sem aparelho"))
        card = F.load(self.cid)
        self.assertEqual(self.row(self.cid, "c1")["status"], "NOT_RUN")
        self.assertIn("dispensado por joana: sem aparelho", card["followups"][-1]["text"])
        self.ok("move", self.cid, "review")
        self.assertEqual(F.outcome(F.load(self.cid)), "aceito-com-ressalvas")

    def test_unseen_criterion_cannot_be_decided(self):
        self.ok("rework", self.cid, "--reason", "x")
        self.ok("move", self.cid, "qa")
        self.assertIn("ainda nao foi visto pelo qa", self.refused(*self.person("--waive")))


class TestCiResults(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def read(self, log):
        return {t["id"]: t["status"] for t in R.read_log(log)}

    def test_unittest_records_each_test_and_a_broken_subtest_fails_it(self):
        (self.tmp / "tests").mkdir()
        (self.tmp / "tests" / "test_x.py").write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self): pass\n"
            "    def test_bad(self): self.fail('x')\n"
            "    def test_err(self): raise RuntimeError\n"
            "    @unittest.skip('x')\n"
            "    def test_skip(self): pass\n"
            "    @unittest.expectedFailure\n"
            "    def test_expected(self): self.fail('x')\n"
            "    def test_sub(self):\n"
            "        for n in (1, 2, 3):\n"
            "            with self.subTest(n=n): self.assertNotEqual(n, 1)\n", encoding="utf-8")
        r = subprocess.run([sys.executable, R.__file__, "unittest", "--start", "tests"],
                           cwd=self.tmp, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.read(r.stdout), {f"tests/test_x.py::T.test_{k}": v for k, v in {
            "ok": "passed", "bad": "failed", "err": "failed", "skip": "skipped", "expected": "skipped", "sub": "failed"}.items()})

    def test_unittest_fails_when_a_module_does_not_load_or_there_is_no_test(self):
        (self.tmp / "tests").mkdir()
        cmd = [sys.executable, R.__file__, "unittest", "--start", "tests"]
        self.assertEqual(subprocess.run(cmd, cwd=self.tmp, capture_output=True, timeout=60).returncode, 1)
        (self.tmp / "tests" / "test_x.py").write_text("import nao_existe_mesmo\n", encoding="utf-8")
        self.assertEqual(subprocess.run(cmd, cwd=self.tmp, capture_output=True, timeout=60).returncode, 1)

    def test_vitest_reports_are_merged_with_paths_from_the_root(self):
        def case(title, status, *path):
            return {"ancestorTitles": ["", *path], "title": title, "status": status}
        source = self.tmp / "unit.json"
        source.write_text(json.dumps({"testResults": [{"name": str(self.tmp / "apps" / "web" / "a.test.ts"), "assertionResults": [
            case("soma", "passed", "conta"), case("divide", "failed", "conta", "zero"), case("x", "pending"), case("y", "todo")]}]}),
            encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(R.main(["vitest", "--root", str(self.tmp), str(source), str(self.tmp / "nada.json")]), 0)
        self.assertIn("nada.json", err.getvalue())
        self.assertEqual(self.read(out.getvalue()), {"apps/web/a.test.ts::conta > soma": "passed", "apps/web/a.test.ts::conta > zero > divide": "failed",
                                          "apps/web/a.test.ts::x": "skipped", "apps/web/a.test.ts::y": "skipped"})

    def test_judge_suggests_the_closest_name(self):
        status, why = R.judge(["tests/test_a.py::TestA.test_uma"], results(um="passed"))
        self.assertEqual(status, "NOT_RUN")
        self.assertIn(T1, why)
        self.assertEqual(R.judge([], results(um="passed"))[0], "NOT_RUN")


if __name__ == "__main__":
    unittest.main()
