"""Driver do OpenWiki: contra um servidor MCP falso (sempre) e contra o real (se OPENWIKI_BIN/openwiki existir)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "factory" / "openwiki_driver.py"
FAKE = ROOT / "tests" / "fake_openwiki_mcp.py"
sys.path.insert(0, str(ROOT / "factory"))
import openwiki_driver as D  # noqa: E402
import factory as F  # noqa: E402


def make_repo(extra_claude=None):
    r = Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    (r / "src").mkdir()
    (r / "src" / "calc.py").write_text('def somar(a, b):\n    """Soma."""\n    return a + b\n\n\nclass Conta:\n    pass\n')
    (r / "README.md").write_text("# Calc\n\nBiblioteca de aritmetica.\nSegunda linha\nfim\n")
    (r / "CLAUDE.md").write_text(extra_claude or "# Calc\n")
    subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], check=True)
    return r


FM = "---\ntype: reference\ntitle: {t}\ndescription: d\ntags: [x]\nsources:\n  - resource: repo://src/calc.py\n---\n\n# {t}\n\ntexto\n"


def spec(pages=("openwiki/calc.md", "openwiki/quickstart.md")):
    plan = [{"path": p, "title": p.split("/")[-1], "purpose": "p", "seedPaths": ["src/calc.py"]} for p in pages]
    body = {p: {"content": FM.format(t=p), "claims": [{"statement": f"claim de {p}", "evidence": ["src/calc.py::def:somar"]}]} for p in pages}
    return {"plan": plan, "pages": body}


class FakeEnv(unittest.TestCase):
    def setUp(self):
        self._old = dict(os.environ)
        os.environ["OPENWIKI_MCP_CMD"] = json.dumps([sys.executable, str(FAKE)])
        for k in ("FAKE_NOOP", "FAKE_STALE", "FAKE_NO_SETUP"):
            os.environ.pop(k, None)
        self.repo = make_repo()

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._old)


class TestEvidence(unittest.TestCase):
    def setUp(self):
        self.r = make_repo()

    def test_symbolic_forms(self):
        ev = lambda s: D.resolve_evidence(self.r, s)
        self.assertEqual(ev("src/calc.py::def:somar"), "repo://src/calc.py#L1-L3")
        self.assertEqual(ev("src/calc.py::class:Conta"), "repo://src/calc.py#L6-L7")
        self.assertEqual(ev("README.md::line:aritmetica"), "repo://README.md#L3-L3")
        self.assertEqual(ev("README.md::line:a:2"), "repo://README.md#L3-L3")   # 2a linha que contem "a" (a 1a e "# Calc")
        self.assertEqual(ev("README.md::lines:1-3"), "repo://README.md#L1-L3")
        self.assertEqual(ev("README.md::range:Biblioteca..fim"), "repo://README.md#L3-L5")
        self.assertEqual(ev("repo://README.md#L1-L2"), "repo://README.md#L1-L2")

    def test_errors_are_explicit(self):
        for bad in ("src/calc.py::def:nao_existe", "src/calc.py::class:Nada", "README.md::line:ausente", "README.md::lines:1-99",
                    "README.md::lines:3-1", "nao/existe.py::def:x", "../etc/passwd::line:root", "README.md::range:fim..Biblioteca",
                    "README.md", "src/calc.py::xyz:1", "repo://README.md#L3", "README.md::def:x"):
            with self.assertRaises(D.DriverError, msg=bad):
                D.resolve_evidence(self.r, bad)

    def test_spec_validation(self):
        r = str(self.r)
        D.validate_spec(r, spec())
        bad = spec(); bad["plan"][0]["path"] = "docs/x.md"
        with self.assertRaises(D.DriverError):
            D.validate_spec(r, bad)
        bad = spec(); del bad["pages"]["openwiki/calc.md"]
        with self.assertRaises(D.DriverError):
            D.validate_spec(r, bad)
        bad = spec(); bad["pages"]["openwiki/calc.md"]["claims"][0]["evidence"] = ["src/calc.py::def:fantasma"]
        with self.assertRaises(D.DriverError):
            D.validate_spec(r, bad)
        bad = spec(); bad["plan"][0]["path"] = "openwiki/../x.md"
        with self.assertRaises(D.DriverError):
            D.validate_spec(r, bad)
        with self.assertRaises(D.DriverError):
            D.validate_spec(r, {"plan": []})


class TestLifecycleFake(FakeEnv):
    def test_dry_run_needs_no_server(self):
        os.environ["OPENWIKI_MCP_CMD"] = json.dumps(["/nonexistent/server"])
        rep = D.run_lifecycle(self.repo, spec(), dry_run=True)
        self.assertEqual(rep["status"], "dry-run")
        self.assertEqual(len(rep["pages"]), 2)

    def test_full_run_reverts_setup_and_reports_only_wiki(self):
        rep = D.run_lifecycle(self.repo, spec(), language="pt-BR")
        self.assertEqual(rep["status"], "complete", rep["notes"])
        self.assertEqual(rep["language"], "pt-BR")
        self.assertEqual({e["path"]: e["action"] for e in rep["side_effects"]},
                         {"CLAUDE.md": "reverted", "AGENTS.md": "reverted", ".github/workflows/openwiki-update.yml": "reverted"})
        self.assertEqual(sorted(D.git_status(self.repo)), sorted(p for p in D.git_status(self.repo) if p.startswith("openwiki/")))
        self.assertFalse((self.repo / ".github").exists())          # diretorio vazio removido
        self.assertEqual((self.repo / "CLAUDE.md").read_text(), "# Calc\n")
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertFalse((self.repo / "openwiki" / ".run.json").exists())
        self.assertTrue(all(p.startswith("openwiki/") for p in rep["files_changed"]))
        self.assertIn("openwiki/calc.md", rep["files_changed"])

    def test_keep_setup_leaves_files(self):
        rep = D.run_lifecycle(self.repo, spec(), keep_setup=True)
        self.assertEqual({e["action"] for e in rep["side_effects"]}, {"kept"})
        self.assertTrue((self.repo / "AGENTS.md").exists())

    def test_never_discards_users_uncommitted_work(self):
        mine = "# Calc\n\nMINHA ALTERACAO nao commitada\n"
        (self.repo / "CLAUDE.md").write_text(mine)
        rep = D.run_lifecycle(self.repo, spec())
        eff = {e["path"]: e["action"] for e in rep["side_effects"]}
        self.assertEqual(eff["CLAUDE.md"], "conflict")           # nao da para separar o que e do usuario: nao reverte
        self.assertIn("MINHA ALTERACAO", (self.repo / "CLAUDE.md").read_text())
        self.assertEqual(eff["AGENTS.md"], "reverted")

    def test_unexpected_outside_file_is_reported_not_deleted(self):
        before = D.git_status(self.repo)
        (self.repo / "estranho.txt").write_text("x")
        eff = D.revert_side_effects(str(self.repo), before)
        self.assertIn({"path": "estranho.txt", "action": "unexpected", "status": "??"}, eff)
        self.assertTrue((self.repo / "estranho.txt").exists())

    def test_docs_report_matches_the_factory_schema(self):
        rep = D.run_lifecycle(self.repo, spec())
        doc = D.docs_report(rep, "FF-900")
        F.validate_report("FF-900", doc)                         # o ingest da Factory aceita
        self.assertEqual(doc["role"], "docs")
        chk = doc["checks"][0]
        self.assertEqual((chk["check"], chk["status"], chk["kind"]), ("openwiki-update", "PASS", "read"))
        self.assertIn("run ", chk["ref"])
        self.assertTrue(all(f["severity"] == "high" for f in doc["findings"]))
        self.assertTrue(all(p.startswith("openwiki/") for p in doc["files_changed"]))

    def test_noop_update(self):
        os.environ["FAKE_NOOP"] = "1"
        rep = D.run_lifecycle(self.repo, spec(), mode="update")
        self.assertEqual(rep["status"], "noop")
        self.assertEqual(D.docs_report(rep, "FF-900")["checks"][0]["status"], "PASS")

    def test_language_change_restarts_when_nothing_was_written(self):
        Path(self.repo, "openwiki").mkdir()
        Path(self.repo, "openwiki", ".run.json").write_text(json.dumps(
            {"runId": "11111111-1111-4111-8111-111111111111", "mode": "init", "phase": "planning", "language": "en", "pages": [], "done": []}))
        rep = D.run_lifecycle(self.repo, spec(), language="pt-BR")
        self.assertEqual(rep["status"], "complete", rep["notes"])
        self.assertEqual(rep["language"], "pt-BR")
        self.assertTrue(any("idioma do run fixo" in n for n in rep["notes"]))

    def test_language_change_refused_when_pages_were_already_done(self):
        Path(self.repo, "openwiki").mkdir()
        Path(self.repo, "openwiki", ".run.json").write_text(json.dumps(
            {"runId": "22222222-2222-4222-8222-222222222222", "mode": "init", "phase": "generating", "language": "en", "pages": [], "done": ["x"]}))
        rep = D.run_lifecycle(self.repo, spec(), language="pt-BR")
        self.assertEqual(rep["status"], "failed")
        self.assertTrue((self.repo / "openwiki" / ".run.json").exists())   # nada foi descartado

    def test_uncovered_queue_page_fails_but_run_stays_resumable(self):
        sp = spec()
        sp["plan"].append({"path": "openwiki/extra.md", "title": "e", "purpose": "p"})   # plano tem 3...
        sp["pages"]["openwiki/extra.md"] = {"content": FM.format(t="extra")}
        run = D.run_lifecycle(self.repo, sp)
        self.assertEqual(run["status"], "complete")
        # ...agora um spec que NAO cobre uma pagina que ja esta na fila do run
        r2 = make_repo()
        Path(r2, "openwiki").mkdir()
        Path(r2, "openwiki", ".run.json").write_text(json.dumps({"runId": "33333333-3333-4333-8333-333333333333", "mode": "init", "phase": "generating",
            "language": "en", "pages": [{"path": "openwiki/fora-do-spec.md", "title": "t"}], "done": []}))
        rep = D.run_lifecycle(r2, spec())
        self.assertEqual(rep["status"], "failed")
        self.assertTrue(any("fora-do-spec" in n for n in rep["notes"]))
        self.assertTrue((r2 / "openwiki" / ".run.json").exists())

    def test_update_revise_confirm_and_retract(self):
        D.run_lifecycle(self.repo, spec(("openwiki/calc.md",)))
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "wiki"], check=True)
        os.environ["FAKE_STALE"] = "1"
        up = {"plan": [{"path": "openwiki/calc.md", "title": "calc", "purpose": "atualizar"}],
              "pages": {"openwiki/calc.md": {"replace": [["texto", "texto novo"]],
                        "revise": [{"match": "claim de openwiki/calc.md", "statement": "claim revisado", "evidence": ["src/calc.py::class:Conta"]}],
                        "confirm": True}}}
        rep = D.run_lifecycle(self.repo, up, mode="update")
        self.assertEqual(rep["status"], "complete", rep["notes"])
        self.assertIn("texto novo", (self.repo / "openwiki" / "calc.md").read_text())
        stored = json.loads((self.repo / "openwiki" / ".claims" / "calc.json").read_text())["claims"]
        self.assertEqual([c["statement"] for c in stored], ["claim revisado"])      # revisado pelo id, nao duplicado
        self.assertEqual(stored[0]["evidence"][0]["resource"], "repo://src/calc.py#L6-L7")

    def test_replace_requires_a_unique_match(self):
        D.run_lifecycle(self.repo, spec(("openwiki/calc.md",)))
        up = {"plan": [{"path": "openwiki/calc.md", "title": "calc", "purpose": "x"}], "pages": {"openwiki/calc.md": {"replace": [["inexistente", "x"]]}}}
        self.assertEqual(D.run_lifecycle(self.repo, up, mode="update")["status"], "failed")

    def test_not_a_git_repo_is_a_clear_error(self):
        with self.assertRaises(D.DriverError):
            D.run_lifecycle(tempfile.mkdtemp(), spec())


class TestCli(FakeEnv):
    def run_cli(self, *args, env=None):
        e = {**os.environ, **(env or {})}
        return subprocess.run([sys.executable, str(DRIVER), *args], capture_output=True, text=True, env=e, timeout=120)

    def test_doctor_lists_all_ten_tools(self):
        r = self.run_cli("doctor", "--root", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["tools_ok"])

    def test_missing_openwiki_is_not_run_exit_2(self):
        sp = self.repo / "spec.json"
        sp.write_text(json.dumps(spec()))
        bindir = tempfile.mkdtemp()                                   # PATH com git, mas SEM openwiki
        os.symlink(shutil.which("git"), os.path.join(bindir, "git"))
        env = {"OPENWIKI_MCP_CMD": "", "OPENWIKI_BIN": "", "PATH": bindir}
        r = subprocess.run([sys.executable, str(DRIVER), "run", "--root", str(self.repo), "--spec", str(sp), "--card", "FF-900"],
                           capture_output=True, text=True, env={**os.environ, **env}, timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr)
        doc = json.loads(r.stdout)
        self.assertEqual(doc["checks"][0]["status"], "NOT_RUN")        # explicito, nunca omitido
        F.validate_report("FF-900", doc)
        d = subprocess.run([sys.executable, str(DRIVER), "doctor", "--root", str(self.repo)], capture_output=True, text=True,
                           env={**os.environ, **env}, timeout=60)
        self.assertEqual(d.returncode, 2)

    def test_run_command_prints_a_report_ready_for_ingest(self):
        sp = self.repo / "spec.json"
        sp.write_text(json.dumps(spec()))
        r = self.run_cli("run", "--root", str(self.repo), "--spec", str(sp), "--card", "FF-900", "--language", "pt-BR")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(r.stdout)
        F.validate_report("FF-900", doc)
        self.assertEqual(doc["checks"][0]["status"], "PASS")

    def test_dry_run_cli_and_failure_exit_codes(self):
        sp = self.repo / "spec.json"
        bad = spec(); bad["pages"]["openwiki/calc.md"]["claims"][0]["evidence"] = ["src/calc.py::def:fantasma"]
        sp.write_text(json.dumps(bad))
        r = self.run_cli("run", "--root", str(self.repo), "--spec", str(sp), "--dry-run")
        self.assertEqual(r.returncode, 1)
        sp.write_text(json.dumps(spec()))
        self.assertEqual(self.run_cli("run", "--root", str(self.repo), "--spec", str(sp), "--dry-run").returncode, 0)


def real_binary():
    exe = os.environ.get("OPENWIKI_BIN") or shutil.which("openwiki")
    return exe if exe and Path(exe).exists() else None


@unittest.skipUnless(real_binary(), "OpenWiki real nao instalado (defina OPENWIKI_BIN ou instale com npm i -g openwiki)")
class TestAgainstRealOpenWiki(unittest.TestCase):
    """Aceitacao contra o servidor MCP real: roda so onde o OpenWiki existe (nao no CI padrao)."""

    def setUp(self):
        self._old = dict(os.environ)
        os.environ.pop("OPENWIKI_MCP_CMD", None)
        os.environ["OPENWIKI_BIN"] = real_binary()
        os.environ["HOME"] = tempfile.mkdtemp()                 # config do OpenWiki fora do HOME real
        self.repo = make_repo()

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._old)

    def test_real_cycle_init_then_update_with_real_drift(self):
        rep = D.run_lifecycle(self.repo, spec(("openwiki/calc.md", "openwiki/quickstart.md")), language="pt-BR")
        self.assertEqual(rep["status"], "complete", rep["notes"])
        self.assertEqual(sorted(D.git_status(self.repo)), sorted(p for p in D.git_status(self.repo) if p.startswith("openwiki/")))
        self.assertEqual((self.repo / "CLAUDE.md").read_text(), "# Calc\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "wiki"], check=True)
        (self.repo / "src" / "calc.py").write_text('def somar(*n):\n    """Soma varios."""\n    return sum(n)\n\n\nclass Conta:\n    pass\n')
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "somar varargs"], check=True)
        up = {"plan": [{"path": "openwiki/calc.md", "title": "calc", "purpose": "atualizar"}],
              "pages": {"openwiki/calc.md": {"replace": [["texto", "texto atualizado"]],
                        "revise": [{"match": "claim de openwiki/calc.md", "statement": "somar soma varios numeros", "evidence": ["src/calc.py::def:somar"]}],
                        "confirm": True}}}
        # 1a tentativa: o OpenWiki enfileira TAMBEM a quickstart (ela cita src/calc.py): o driver recusa e o run fica retomavel
        r_bad = D.run_lifecycle(self.repo, up, mode="update", language="pt-BR")
        self.assertEqual(r_bad["status"], "failed")
        self.assertTrue(any("openwiki/quickstart.md" in n and "confirm" in n for n in r_bad["notes"]), r_bad["notes"])
        self.assertTrue((self.repo / "openwiki" / ".run.json").exists())
        # 2a: o spec passa a cobrir a pagina afetada e RETOMA o mesmo run
        up["plan"].append({"path": "openwiki/quickstart.md", "title": "q", "purpose": "reconfirmar"})
        up["pages"]["openwiki/quickstart.md"] = {"confirm": True}
        r2 = D.run_lifecycle(self.repo, up, mode="update", language="pt-BR")
        self.assertEqual(r2["status"], "complete", r2["notes"])
        self.assertIn("texto atualizado", (self.repo / "openwiki" / "calc.md").read_text())


if __name__ == "__main__":
    unittest.main()
