"""Identificacao de PR/merge para o CI/CD: categorias, card, saidas seguras, wiki-check/drift e comentario."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import ci_identify as C  # noqa: E402


class TestClassify(unittest.TestCase):
    def test_categories(self):
        cases = {
            "openwiki/index.md": "wiki", "openwiki/.claims/a.json": "wiki", ".github/workflows/ci.yml": "workflows",
            ".claude/hooks/bash_guard.py": "agents", ".cursor/hooks/adapt.py": "agents", ".mcp.json": "agents", "CLAUDE.md": "agents", "AGENTS.md": "agents",
            "factory/factory.py": "factory", "tools/review_rules.py": "factory", "tests/test_factory.py": "factory",
            "tests/test_openwiki_driver.py": "factory", "tests/test_branch_wall.py": "factory",
            "tests/test_cursor_adapt.py": "factory", "tests/test_strict_allowlist_v6.py": "factory",
            "src/api/orders.py": "product", "src/ui/filters.js": "product", "tests/test_orders.py": "product",
            "tests/test_product_live.py": "product", "tests/test_product_screen.py": "product",
            "apps/web/src/App.tsx": "product", "apps/server/src/factory/FactoryBoard.ts": "product", "apps/web/AGENTS.md": "product",
            "packages/shared/src/x.ts": "product", "infra/relay/x.ts": "product",
            "README.md": "docs", "docs/specs/x.md": "docs", "LICENSE": "other", "./src/api/x.py": "product", "SRC\\api\\x.py": "product",
        }
        for path, kind in cases.items():
            self.assertEqual(C.categorize(path), kind, path)

    def test_identify_flags(self):
        wiki = C.identify(["openwiki/a.md", "openwiki/.claims/a.json"], "factory/FF-004", "wiki")
        self.assertEqual((wiki["only_wiki"], wiki["run_product_tests"], wiki["wiki_refresh"], wiki["card"]), (True, False, False, "FF-004"))
        prod = C.identify(["src/api/orders.py", "tests/test_orders.py"], "factory/FF-001", "fix")
        self.assertEqual((prod["run_product_tests"], prod["wiki_refresh"], prod["only_docs"]), (True, True, False))
        docs = C.identify(["README.md", "openwiki/x.md"], "", "")
        self.assertEqual((docs["only_docs"], docs["run_product_tests"], docs["wiki_refresh"]), (True, False, False))
        wf = C.identify([".github/workflows/ci.yml", "src/a.py"], "", "")
        self.assertTrue(wf["touches_workflows"])
        self.assertTrue(C.identify([".claude/settings.json"], "", "")["touches_agents"])
        empty = C.identify([], "", "")
        self.assertEqual((empty["kinds"], empty["run_product_tests"], empty["run_cross_platform"]), ([], True, True))

    def test_only_docs_or_wiki_waive_the_product_tests(self):
        cases = [
            (["README.md", "docs/specs/x.md", "openwiki/a.md"], False),
            (["apps/web/src/a.ts"], True),
            (["packages/shared/src/a.ts", "docs/specs/x.md"], True),
            (["infra/relay/a.ts"], True),
            (["apps/web/src/a.test.ts", "apps/server/src/factory/FactoryBoard.test.ts"], True),  # apagar testes roda
            (["factory/factory.py"], True),
            (["LICENSE"], True),
            ([], True),                                                                         # desconhecida roda
            (["", "  "], True),
        ]
        for paths, expected in cases:
            self.assertIs(C.identify(paths)["run_product_tests"], expected, paths)

    def test_cross_platform_is_skipped_only_for_product_prs(self):
        cases = [
            (["src/api/orders.py", "tests/test_orders.py"], False),
            (["apps/web/src/a.ts", "packages/shared/src/b.ts", "infra/c.ts"], False),
            (["src/ui/filters.js", "docs/specs/feature-map.json", "openwiki/a.md"], False),
            (["src/a.py", "factory/factory.py"], True),
            (["src/a.py", "tests/test_novo.py"], True),       # teste nao listado cai em other
            (["LICENSE"], True),
            (["README.md", "openwiki/a.md"], True),           # sem produto: nao dispensa
            ([], True),
        ]
        for paths, expected in cases:
            self.assertIs(C.identify(paths)["run_cross_platform"], expected, paths)

    def test_no_factory_test_is_classified_as_product(self):
        product = [p.name for p in (ROOT / "tests").glob("*.py") if C.categorize(f"tests/{p.name}") == "product"]
        self.assertEqual([n for n in product if not (n == "test_orders.py" or n.startswith("test_product_"))], [])

    def test_card_resolution(self):
        self.assertEqual(C.card_from("factory/FF-004", "qualquer"), "FF-004")
        self.assertEqual(C.card_from("feature/x", "FF-012: corrige filtro"), "FF-012")
        self.assertEqual(C.card_from("factory/FF-004-x", ""), "")                  # branch parecida nao vale
        self.assertEqual(C.card_from("factory/ff-004", "sem card"), "")
        self.assertEqual(C.card_from("factory/FF-004", "FF-999 outro"), "FF-004")  # a branch exata tem prioridade
        self.assertEqual(C.card_from("x", "FF-004; rm -rf / && echo $(id)"), "FF-004")


class TestOutputsAreClosedDomain(unittest.TestCase):
    def test_title_cannot_inject_outputs(self):
        evil = "x\nrun_product_tests=true\ncard=FF-666\n::set-output name=pwn::1"
        info = C.identify(["openwiki/a.md"], "feature/x\nfoo=bar", evil)
        lines = C.github_output_lines(info)
        keys = [l.split("=", 1)[0] for l in lines]
        self.assertEqual(keys, ["card", "kinds", "only_wiki", "only_docs", "run_product_tests","run_cross_platform", "touches_workflows", "touches_agents", "wiki_refresh"])
        self.assertTrue(all("\n" not in l for l in lines))
        self.assertIn("run_product_tests=false", lines)                              # a injecao nao mudou o valor
        self.assertEqual(sum(l.startswith("run_product_tests=") for l in lines), 1)  # e nao criou uma 2a chave
        self.assertEqual(sum(l.startswith("card=") for l in lines), 1)
        self.assertFalse(any("::" in l for l in lines))                              # nenhum comando de workflow
        # o card vem do titulo (fallback so indicativo, validado por regex): sai como UMA linha limpa
        self.assertIn("card=FF-666", lines)
        # ja a branch exata `factory/FF-NNN` tem prioridade sobre qualquer titulo
        self.assertEqual(C.card_from("factory/FF-004", evil), "FF-004")

    def test_values_are_booleans_or_fixed_tokens(self):
        for l in C.github_output_lines(C.identify(["src/a.py", ".github/x.yml"], "factory/FF-003", "t")):
            k, v = l.split("=", 1)
            self.assertRegex(v, r"^(true|false|FF-\d{3,}|[a-z,]*)$", l)

    def test_cli_writes_github_output_and_prints_json(self):
        out = Path(tempfile.mkdtemp()) / "out.txt"
        pf = out.parent / "paths.txt"
        pf.write_text("src/api/orders.py\nopenwiki/x.md\n")
        r = subprocess.run([sys.executable, str(ROOT / "factory" / "ci_identify.py"), "identify", "--branch", "factory/FF-001",
                            "--title", "t", "--paths-file", str(pf), "--github-output"], capture_output=True, text=True,
                           env={**os.environ, "GITHUB_OUTPUT": str(out)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["card"], "FF-001")
        self.assertIn("run_product_tests=true", out.read_text())

    def test_cli_runs_the_product_tests_when_the_change_list_is_empty(self):
        d = Path(tempfile.mkdtemp())
        (d / "paths.txt").write_text("")
        r = subprocess.run([sys.executable, str(ROOT / "factory" / "ci_identify.py"), "identify", "--paths-file", str(d / "paths.txt"),
                            "--github-output"], capture_output=True, text=True, env={**os.environ, "GITHUB_OUTPUT": str(d / "out.txt")})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("run_product_tests=true", (d / "out.txt").read_text())

    def test_env_vars_feed_branch_and_title(self):
        r = subprocess.run([sys.executable, str(ROOT / "factory" / "ci_identify.py"), "identify"], input="README.md\n", capture_output=True,
                           text=True, env={**os.environ, "CI_BRANCH": "factory/FF-007", "CI_PR_TITLE": "t"})
        self.assertEqual(json.loads(r.stdout)["card"], "FF-007")


class TestWiki(unittest.TestCase):
    def wiki(self, files):
        root = Path(tempfile.mkdtemp())
        for rel, content in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
        return root

    def test_wiki_check(self):
        self.assertEqual(C.check_wiki(self.wiki({}))["present"], False)
        ok = self.wiki({"openwiki/a.md": "---\nx: 1\n---\n# a", "openwiki/.page-manifest.json": "{}", "openwiki/.claims/a.json": '{"claims": []}'})
        self.assertTrue(C.check_wiki(ok)["ok"])
        bad = self.wiki({"openwiki/a.md": "sem frontmatter", "openwiki/.claims/a.json": "{lixo", "openwiki/.run.json": "{}"})
        probs = " | ".join(C.check_wiki(bad)["problems"])
        for frag in ("sem frontmatter", "JSON invalido", ".page-manifest.json ausente", ".run.json versionado"):
            self.assertIn(frag, probs)

    def test_wiki_check_ignores_generated_subdir_index_but_not_content_pages(self):
        w = self.wiki({"openwiki/a.md": "---\nx: 1\n---\n# a", "openwiki/.page-manifest.json": "{}",
                       "openwiki/factory/index.md": "# Arquivos\n\n- [x](x.md)", "openwiki/factory/x.md": "---\nx: 1\n---\n# x"})
        self.assertTrue(C.check_wiki(w)["ok"], C.check_wiki(w))
        bad = self.wiki({"openwiki/.page-manifest.json": "{}", "openwiki/factory/index.md": "# Arquivos", "openwiki/factory/x.md": "sem fm"})
        self.assertEqual(C.check_wiki(bad)["problems"], ["openwiki/factory/x.md: sem frontmatter"])

    def test_wiki_drift(self):
        w = self.wiki({"openwiki/.last-update.json": json.dumps({"gitHead": "aaa111"})})
        self.assertTrue(C.wiki_drift(w, "bbb222", ["src/api/orders.py"])["stale"])
        self.assertFalse(C.wiki_drift(w, "bbb222", ["README.md", "openwiki/x.md"])["stale"])      # docs/wiki nao desatualizam
        self.assertFalse(C.wiki_drift(w, "aaa111", ["src/api/orders.py"])["stale"])               # mesmo commit
        self.assertFalse(C.wiki_drift(self.wiki({}), "bbb", ["src/a.py"])["stale"])
        broken = self.wiki({"openwiki/.last-update.json": "{lixo"})
        self.assertTrue(C.wiki_drift(broken, "bbb", [])["stale"])


class TestReport(unittest.TestCase):
    def test_merged_report_never_claims_the_product_tests_passed(self):
        url = "https://github.com/o/r/actions/runs/123"
        ok = {"factory": "success", "lint": "success", "wiki": "success", "product": "success"}
        md = C.render_report("merged", "FF-004", ["product"], ok, url, {"wiki_refresh": True})
        self.assertIn("FF-004", md)
        self.assertIn("openwiki-update", md)
        row = next(l for l in md.splitlines() if l.startswith("| product-tests"))
        self.assertIn("NOT_RUN", row)
        self.assertNotIn("passou", row)
        self.assertNotIn("factory.py evidence", md)
        self.assertIn("https://github.com/o/r/actions/workflows/ci.yml?query=branch%3Amain", md)
        self.assertNotIn("FALHOU", md)

    def test_cli_report_has_no_product_result_argument(self):
        r = subprocess.run([sys.executable, str(ROOT / "factory" / "ci_identify.py"), "report", "--product", "success"],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)

    def test_failures_and_warnings(self):
        md = C.render_report("merged", "FF-001", ["product", "workflows"], {"factory": "failure", "lint": "success"}, "",
                             {"touches_workflows": True, "touches_agents": True})
        self.assertIn("FALHOU", md)
        self.assertIn("Falhas", md)
        self.assertIn("altera `.github/`", md)
        self.assertIn("`.claude/`", md)

    def test_free_text_never_reaches_the_comment(self):
        md = C.render_report("<script>", "FF-1; rm -rf", ["wiki", "<img src=x>", "injetado"], {"factory": "ok; curl evil", "lint": "success"},
                             "https://evil.example/x", {})
        for frag in ("<script>", "rm -rf", "<img", "injetado", "evil", "curl"):
            self.assertNotIn(frag, md)
        self.assertIn("nao identificado", md)
        self.assertIn("nao executado", md)


if __name__ == "__main__":
    unittest.main()
