"""Seguranca dos workflows: o lint pega o que deve, os workflows reais passam, e a estrutura esperada existe."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import ci_identify as C  # noqa: E402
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


class TestRealWorkflows(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / ".github" / "workflows"
        self.text = {f.name: f.read_text() for f in self.dir.glob("*.yml")}

    def test_real_workflows_pass_the_lint(self):
        r = L.lint_dir(str(ROOT))
        self.assertEqual(r["problems"], [])
        self.assertEqual(sorted(Path(f).name for f in r["files"]), ["ci.yml", "openwiki-update.yml", "post-merge.yml"])

    def test_ci_runs_on_pr_and_main(self):
        ci = self.text["ci.yml"]
        for ev in ("pull_request:", "push:", "workflow_dispatch:", "schedule:"):
            self.assertIn(ev, ci)
        for job in ("travas", "factory-tests", "product-tests"):
            self.assertRegex(ci, rf"(?m)^\s+name: {job}$")
        self.assertIn("python3 -m unittest tests.test_orders", ci)
        self.assertIn("python3 -m unittest discover -s tests", ci)
        self.assertIn("FACTORY_SCREEN_DIR:", ci)
        self.assertIn("name: client-agent-screenshots", ci)
        self.assertIn("client-agent-screenshots/*.png", ci)
        self.assertNotIn("record_video", ci)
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
        # dispensa = identificacao OK E (testes ausentes OU PR com 'false' explicito); vazio ou falha roda
        product_skip = ("!(needs.travas.outputs.identify_outcome == 'success' && (needs.travas.outputs.product_tests_absent == 'true' "
                        "|| (github.event_name == 'pull_request' && needs.travas.outputs.run_product_tests == 'false'))) }}")
        skip = ("!(github.event_name == 'pull_request' && needs.travas.outputs.identify_outcome == 'success' "
                "&& needs.travas.outputs.{} == 'false') }}}}")
        line = lambda block, key: re.search(rf"(?m)^ +{key}: (.*)$", block).group(1)
        for name, condition in (("product-tests", "${{ always() && " + product_skip),
                                ("cross-platform", "${{ !cancelled() && github.event_name != 'push' && "
                                                   + skip.format("run_cross_platform"))):
            self.assertIn("needs: travas", job(name), name)
            self.assertEqual(line(job(name), "if"), condition, name)
        # always() ignora cancel-in-progress: o informativo seguraria a fila dos checks obrigatorios
        self.assertNotIn("always()", re.sub(r"#.*", "", job("cross-platform")))
        # a ausencia e conferida na base e no resultado: apagar os testes num PR nao dispensa
        # em rebase com varios commits HEAD^1 nao e a base: push e pos-merge informam a base do evento.
        # So no push: em PR atualizado `before` e o commit anterior do proprio PR, e dois pushes dispensariam o check
        for wf, base in (("ci.yml", "github.event_name == 'push' && github.event.before || ''"), ("post-merge.yml", "github.event.pull_request.base.sha")):
            self.assertIn("BASE_SHA: ${{ " + base + " }}", self.text[wf], wf)
            self.assertIn("--tree-file", self.text[wf], wf)
        self.assertIn("fetch-depth: 2", travas)
        self.assertEqual(line(job("cross-platform"), "os"),
                         "${{ fromJSON(github.event_name == 'pull_request' && '[\"windows-latest\"]' "
                         "|| '[\"macos-latest\", \"windows-latest\"]') }}")
        self.assertEqual(line(job("cross-platform"), "continue-on-error"), "${{ github.event_name == 'pull_request' }}")
        for name in ("factory-tests", "product-tests"):
            self.assertNotIn("continue-on-error", job(name), name)

    @unittest.skipIf(os.name == "nt", "a linha do workflow roda em bash no ubuntu-latest")
    def test_deleting_the_product_tests_does_not_waive_them(self):
        """Roda a linha real do ci.yml num repositorio temporario."""
        line = re.search(r"(?m)^ +(\{ .*git ls-tree .*)$", self.text["ci.yml"]).group(1)
        self.assertIn(line, self.text["post-merge.yml"])
        repo, tmp = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *a],
                                        cwd=repo, check=True, capture_output=True)

        def absent(base="", cwd=repo):
            subprocess.run(["bash", "-e", "-c", line], cwd=cwd, check=True, capture_output=True,
                           env={**os.environ, "RUNNER_TEMP": str(tmp), "BASE_SHA": base})
            return C.product_tests_absent((tmp / "tree.txt").read_text().splitlines())

        def commit(rel, delete=False):
            (repo / rel).parent.mkdir(exist_ok=True)
            (repo / rel).unlink() if delete else (repo / rel).write_text("x")
            git("add", "-A")
            git("commit", "-qm", "x")

        git("init", "-q")
        commit("tests/test_factory.py")
        self.assertFalse(absent())                          # sem commit pai o git falha: roda
        commit("a.py")
        self.assertTrue(absent())                           # ausentes nos dois lados: dispensa
        commit("tests/test_orders.py")
        self.assertFalse(absent())                          # PR que cria os testes: roda
        commit("tests/test_orders.py", delete=True)
        self.assertFalse(absent())                          # PR que apaga os testes: roda e falha
        commit("b.py")                                      # rebase de varios commits: HEAD^1 ja nao tem os testes
        rev = lambda ref: subprocess.run(["git", "rev-parse", ref], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
        clone = tmp / "clone"                               # raso, como o checkout do CI
        subprocess.run(["git", "clone", "-q", "--depth=2", repo.as_uri(), str(clone)], check=True, capture_output=True)
        self.assertFalse(absent(rev("HEAD~2"), clone))      # base do evento ainda tinha os testes: roda
        self.assertTrue(absent(rev("HEAD~1"), clone))       # base sem testes: dispensa
        self.assertFalse(absent("0" * 40, clone))           # base que nao existe: roda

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
                 "ea165f8d65b6e75b540449e92b4886f43607fa02"}
        for name, text in self.text.items():
            for ref in re.findall(r"uses:\s*[^@\s]+@([0-9a-f]{40})", text):
                self.assertIn(ref, known, f"{name}: SHA nao reconhecido {ref}")


if __name__ == "__main__":
    unittest.main()
