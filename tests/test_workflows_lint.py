"""Seguranca dos workflows: o lint pega o que deve, os workflows reais passam, e a estrutura esperada existe."""
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import ci_lint_workflows as L  # noqa: E402

HDR = "name: x\non: push\npermissions:\n  contents: read\njobs:\n  a:\n    runs-on: u\n    steps:\n"
SHA = "22a9089034f40e5a961c8808d113e2c98fb63676"


def has(problems, code):
    return any(f" {code} " in p for p in problems)


class TestLintRules(unittest.TestCase):
    def test_each_rule_catches_its_violation(self):
        cases = {
            "W1": HDR + "      - uses: actions/checkout@v4\n",
            "W2": "name: x\non: push\njobs:\n  a:\n    runs-on: u\n    steps:\n      - run: echo oi\n",
            "W3": "name: x\non:\n  pull_request_target:\npermissions:\n  contents: read\njobs: {}\n",
            "W4": HDR + "      - run: echo ${{ github.event.pull_request.title }}\n",
            "W4b": HDR + "      - run: |\n          echo ok\n          echo \"${{ github.head_ref }}\"\n",
            "W5": HDR + "      - run: gh pr merge --auto 1\n",
            "W5b": HDR + "      - run: gh pr review 1 --approve\n",
            "W6": HDR + f"      - uses: peter-evans/create-pull-request@{SHA}\n        with:\n          add-paths: openwiki\n",
            "W6b": HDR + f"      - uses: peter-evans/create-pull-request@{SHA}\n        with:\n          draft: true\n          add-paths: openwiki,.github/workflows/a.yml\n",
        }
        for code, text in cases.items():
            self.assertTrue(has(L.lint(text, code), code[:2]), f"{code} deveria ser pego: {L.lint(text, code)}")

    def test_safe_patterns_are_not_flagged(self):
        ok = HDR + (f"      - uses: actions/checkout@{SHA} # v4.3.1\n        with:\n          persist-credentials: false\n"
                    "      - env:\n          T: ${{ github.event.pull_request.title }}\n        run: echo \"$T\"\n"
                    "      - run: echo ${{ github.run_id }}\n"
                    f"      - uses: peter-evans/create-pull-request@{SHA}\n        with:\n          draft: true\n          add-paths: openwiki\n")
        self.assertEqual(L.lint(ok, "ok"), [])

    def test_comments_are_not_code(self):
        t = "# nao usa pull_request_target nem gh pr merge --auto\n" + HDR + "      - run: echo oi # ${{ github.head_ref }} so comentario\n"
        self.assertEqual(L.lint(t, "c"), [])

    def test_copilot_findings_regression(self):
        # 1) '#' dentro de bloco `run: |` nao e comentario YAML: a expressao continua sendo injecao
        t1 = HDR + "      - run: |\n          echo \"# ${{ github.event.pull_request.title }}\"\n"
        self.assertTrue(has(L.lint(t1, "t1"), "W4"), L.lint(t1, "t1"))
        # 2) expressao no meio do script, em varias linhas, tambem
        t2 = HDR + "      - run: |\n          a=1\n          b=${{ github.head_ref }}\n"
        self.assertTrue(has(L.lint(t2, "t2"), "W4"))
        # 3) `- run: |` seguido de `env:` irmao: o env NAO faz parte do script (nao e falso positivo)
        t3 = HDR + "      - run: |\n          echo \"$T\"\n        env:\n          T: ${{ github.event.pull_request.title }}\n"
        self.assertEqual(L.lint(t3, "t3"), [])
        # 4) add-paths multilinha com .github deve ser pego; o formato multilinha limpo passa
        cpr = f"      - uses: peter-evans/create-pull-request@{SHA}\n        with:\n          draft: true\n"
        bad = HDR + cpr + "          add-paths: |\n            openwiki\n            .github/workflows\n"
        self.assertTrue(has(L.lint(bad, "bad"), "W6"), L.lint(bad, "bad"))
        bad2 = HDR + cpr + "          add-paths: |\n            *\n"
        self.assertTrue(has(L.lint(bad2, "bad2"), "W6"))
        good = HDR + cpr + "          add-paths: |\n            openwiki\n"
        self.assertEqual(L.lint(good, "good"), [])
        # 5) draft: true de OUTRO passo nao vale para o create-pull-request
        other = HDR + "      - run: echo\n        with:\n          draft: true\n" + f"      - uses: peter-evans/create-pull-request@{SHA}\n        with:\n          add-paths: openwiki\n"
        self.assertTrue(has(L.lint(other, "o"), "W6"))

    def test_unpinned_local_action_is_fine_but_remote_is_not(self):
        self.assertEqual(L.lint(HDR + "      - uses: ./.github/actions/x\n", "l"), [])
        self.assertTrue(has(L.lint(HDR + f"      - uses: a/b@{SHA[:39]}\n", "short"), "W1"))

    def test_local_actions_are_linted_without_requiring_permissions(self):
        root = Path(tempfile.mkdtemp())
        head = "name: a\nruns:\n  using: composite\n  steps:\n"
        for rel, step in (("ok/action.yml", f"    - uses: a/b@{SHA}\n"), ("bad/action.yml", "    - uses: a/b@v1\n"),
                          ("deep/er/action.yaml", "    - shell: bash\n      run: echo ${{ github.head_ref }}\n")):
            p = root / ".github" / "actions" / rel
            p.parent.mkdir(parents=True)
            p.write_text(head + step)
        r = L.lint_dir(str(root))
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["files"]), 3)
        self.assertEqual(len(r["problems"]), 2, r["problems"])
        self.assertTrue(has(r["problems"], "W1") and has(r["problems"], "W4"), r["problems"])


class TestRealWorkflows(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / ".github" / "workflows"
        self.text = {f.name: f.read_text() for f in self.dir.glob("*.yml")}

    def test_real_workflows_pass_the_lint(self):
        r = L.lint_dir(str(ROOT))
        self.assertEqual(r["problems"], [])
        files = [Path(f).as_posix() for f in r["files"]]
        self.assertEqual(sorted(Path(f).name for f in files if "/workflows/" in f), ["ci.yml", "openwiki-update.yml", "post-merge.yml"])
        self.assertIn(".github/actions/setup-ci-deps/action.yml", files)
        self.assertFalse([f for f in files if "workflows-upstream" in f])

    def test_ci_runs_on_pr_and_main(self):
        ci = self.text["ci.yml"]
        for ev in ("pull_request:", "push:", "workflow_dispatch:", "schedule:"):
            self.assertIn(ev, ci)
        for job in ("travas", "factory-tests", "product-tests"):
            self.assertRegex(ci, rf"(?m)^\s+name: {job}$")
        self.assertIn("ci_results.py unittest --start tests", ci)
        for job in ("factory-tests", "product-tests"):  # `factory.py prove` le estes artefatos
            self.assertIn(f"name: test-results-{job}\n", ci)
        self.assertNotIn("secrets.", ci)                                   # CI de PR nunca usa segredos
        self.assertIn("permissions:\n  contents: read", ci)

    def test_travas_runs_every_step_and_skips_need_an_explicit_false(self):
        ci = self.text["ci.yml"]
        job = lambda n: re.search(rf"(?ms)^  {n}:\n(.*?)(?=^  \S|\Z)", ci).group(1)
        travas = job("travas")
        for cmd in ("ci_identify.py identify", "branch_wall.py --rules", "ci_lint_workflows.py .", "ci_identify.py wiki-check"):
            self.assertIn(cmd, travas)
        self.assertEqual(travas.count("if: ${{ !cancelled() }}"), 4)
        self.assertNotIn("continue-on-error", travas)
        self.assertIn("identify_outcome: ${{ steps.id.outcome }}", travas)
        self.assertNotRegex(job("factory-tests"), r"(?m)^    (if|needs):")  # roda em todo PR
        # dispensa = PR com identificacao OK e 'false' explicito; vazio ou falha roda
        skip = ("!(github.event_name == 'pull_request' && needs.travas.outputs.identify_outcome == 'success' "
                "&& needs.travas.outputs.{} == 'false') }}}}")
        line = lambda block, key: re.search(rf"(?m)^ +{key}: (.*)$", block).group(1)
        for name, condition in (("product-tests", "${{ always() && " + skip.format("run_product_tests")),
                                ("cross-platform", "${{ !cancelled() && github.event_name != 'push' && "
                                                   + skip.format("run_cross_platform"))):
            self.assertIn("needs: travas", job(name), name)
            self.assertEqual(line(job(name), "if"), condition, name)
        # always() ignora cancel-in-progress: o informativo seguraria a fila dos checks obrigatorios
        self.assertNotIn("always()", re.sub(r"#.*", "", job("cross-platform")))
        self.assertIn("fetch-depth: 2", travas)
        self.assertEqual(line(job("cross-platform"), "os"),
                         "${{ fromJSON(github.event_name == 'pull_request' && '[\"windows-latest\"]' "
                         "|| '[\"macos-latest\", \"windows-latest\"]') }}")
        self.assertEqual(line(job("cross-platform"), "continue-on-error"), "${{ github.event_name == 'pull_request' }}")
        for name in ("factory-tests", "product-tests"):
            self.assertNotIn("continue-on-error", job(name), name)

    def test_product_job_runs_the_three_suites_and_cannot_be_greened(self):
        job = re.search(r"(?ms)^  product-tests:\n(.*?)(?=^  \S|\Z)", self.text["ci.yml"]).group(1)
        code = re.sub(r"(?m)^\s*#.*\n", "", job)
        self.assertRegex(code, r"(?m)^    runs-on: ubuntu-24\.04$")
        suites = {}
        for step in re.split(r"(?m)^      - ", code)[1:]:
            m = re.search(r"(?m)^        run: (vp test .*)$", step)
            if m:
                wd = re.search(r"(?m)^        working-directory: (.*)$", step).group(1)
                suites[(wd, m.group(1))] = re.search(r"(?m)^        if: (.*)$", step).group(1)
        # cada suite grava o proprio relatorio; `ci_results.py vitest` junta os tres
        out = ' --reporter=default --reporter=github-actions --reporter=json --outputFile.json="$RUNNER_TEMP/{}.json"'.format
        self.assertEqual(sorted(suites), [("apps/server", "vp test run src/factory" + out("server-factory")),
                                          ("apps/web", "vp test run --project browser" + out("web-browser")),
                                          ("apps/web", "vp test run --project unit" + out("web-unit"))])
        for name in ("server-factory", "web-browser", "web-unit"):
            self.assertEqual(code.count(f'"$RUNNER_TEMP/{name}.json"'), 2, name)
        for condition in suites.values():       # roda apos falha de outra suite, mas so com o preparo ok
            self.assertRegex(condition, r"^\$\{\{ !cancelled\(\) && steps\.(setup|chromium)\.outcome == 'success' \}\}$")
        for ident in ("setup", "chromium"):
            self.assertRegex(code, rf"(?m)^        id: {ident}$")
        for banned in ("continue-on-error", "secrets.", "github.token", "passWithNoTests", "--retry", "|| true"):
            self.assertNotIn(banned, code)
        self.assertIn("uses: ./.github/actions/setup-ci-deps\n", code)
        self.assertNotIn("task-cache-read-token", code)
        self.assertIn("persist-credentials: false", code)
        self.assertRegex(code, r"(?m)^    permissions:\n      contents: read\n    steps:")
        self.assertRegex(code, r"(?m)^    timeout-minutes: 30$")

    def test_post_merge_does_not_run_or_report_product_tests(self):
        pm = self.text["post-merge.yml"]
        for frag in ("tests.test_orders", "R_PRODUCT", "--product", "BASE_SHA", "--tree-file"):
            self.assertNotIn(frag, pm)

    def test_review_events_never_skip_the_required_checks(self):
        # revisao pulava os jobs, e o GitHub conta check obrigatorio pulado como aprovado
        ci = re.sub(r"#.*", "", self.text["ci.yml"])
        self.assertNotIn("pull_request_review", ci)
        self.assertNotIn("github.event.review", ci)
        travas = re.search(r"(?ms)^  travas:\n(.*?)(?=^  \S|\Z)", ci).group(1)
        self.assertNotRegex(travas, r"(?m)^    (if|needs):")

    def test_post_merge_only_after_a_real_merge_with_least_privilege(self):
        pm = self.text["post-merge.yml"]
        self.assertIn("types: [closed]", pm)
        self.assertIn("github.event.pull_request.merged == true", pm)
        self.assertIn("merge_commit_sha", pm)
        self.assertNotIn("pull_request_target:", re.sub(r"#.*", "", pm))
        self.assertNotIn("contents: write", pm)
        self.assertIn("pull-requests: write", pm)
        self.assertNotIn("gh pr merge", pm)
        self.assertIn("ci_identify.py report", pm)
        self.assertRegex(pm, r"head\.repo\.full_name == github\.repository")   # fork: sem POST (token somente leitura)

    @unittest.skipIf(os.name == "nt", "o passo real e bash e o job roda em ubuntu")
    def test_post_merge_final_step_fails_on_any_single_failure(self):
        step = re.search(r"(?ms)^      - name: Falhar se alguma verificacao falhou\n(.*?)(?=^      - |\Z)",
                         self.text["post-merge.yml"]).group(1)
        script = textwrap.dedent(step.split("        run: |\n", 1)[1])
        names = ("R_FACTORY", "R_LINT", "R_WIKI")

        def rc(failed):
            env = {**os.environ, **{n: "failure" if n == failed else "success" for n in names}}
            return subprocess.run(["bash", "-eo", "pipefail", "-c", script], env=env, capture_output=True).returncode

        for name in names:
            with self.subTest(failed=name):
                self.assertEqual(rc(name), 1)
        self.assertEqual(rc(None), 0)

    def test_openwiki_update_is_draft_restricted_and_does_not_loop(self):
        ow = self.text["openwiki-update.yml"]
        self.assertIn("draft: true", ow)
        self.assertIn("add-paths: openwiki", ow)
        self.assertRegex(ow, r"paths-ignore:\s*\n\s*- \"openwiki/\*\*\"")        # o PR da wiki nao re-dispara o update
        self.assertIn("npm install --global openwiki@0.9.0", ow)                 # versao fixada
        self.assertIn("steps.key.outputs.configured == 'true'", ow)              # sem chave: so avisa, nao falha
        self.assertIn("OPENWIKI_TELEMETRY_DISABLED", ow)
        self.assertNotIn(".github/workflows/openwiki-update.yml,", ow)           # nao inclui o proprio workflow no PR
        self.assertNotIn("auto-merge", re.sub(r"#.*", "", ow).replace("nenhum auto-merge", ""))

    def test_every_action_is_pinned_to_a_known_sha(self):
        known = {"34e114876b0b11c390a56381ad16ebd13914f8d5", "a26af69be951a213d495a4c3e4e4022e16d87065",
                 "49933ea5288caeca8642d1e84afbd3f7d6820020", "22a9089034f40e5a961c8808d113e2c98fb63676",
                 "043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
                 "ea165f8d65b6e75b540449e92b4886f43607fa02", "55cc8345863c7cc4c66a329aec7e433d2d1c52a9",
                 "250f29ce396baf5e8f24498e17c0dfdebabc26eb"}
        actions = {str(f): f.read_text() for f in (ROOT / ".github" / "actions").rglob("action.y*ml")}
        for name, text in {**self.text, **actions}.items():
            for ref in re.findall(r"uses:\s*[^@\s]+@([0-9a-f]{40})", text):
                self.assertIn(ref, known, f"{name}: SHA nao reconhecido {ref}")


if __name__ == "__main__":
    unittest.main()
