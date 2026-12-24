"""Regressao dos achados do red team do nucleo (CLI + MCP). Cada teste cita o achado."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MCP_PY = ROOT / "factory" / "mcp_server.py"
sys.path.insert(0, str(ROOT / "factory"))
import factory as F  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_github  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        fake_github.origin(self)
        fake_github.branch(self)
        self.tmp = Path(tempfile.mkdtemp())
        F.ROOT, F.LOCK, F.DISPATCH = self.tmp, self.tmp / ".lock", self.tmp / "dispatch.jsonl"
        F.CARDS, F.SPECS, F.REPORTS, F.TRAIL = (self.tmp / "cards", self.tmp / "specs",
                                                self.tmp / "reports", self.tmp / "trail.jsonl")
        os.environ.pop("FACTORY_TRAIL_KEY", None)
        os.environ.pop("FACTORY_HUMANS", None)

    def cli(self, *a):
        return F.main(list(a))

    def new_card(self, to="ready", slices=("backend:src/api/",)):
        self.cli("open", "--title", "t", "--request", "r", "--criterion", "c")
        cid = sorted(p.stem for p in F.CARDS.glob("*.json"))[-1]
        self.cli("triage", cid)
        if to == "ready":
            return cid
        self.cli("gate", cid, "implementation", "suspend")
        self.cli("gate", cid, "implementation", "approve", "--by", "joana")
        self.cli("plan", cid, *[x for s in slices for x in ("--slice", s)])
        if to == "planned":
            return cid
        self.cli("move", cid, "build")
        if to == "build":
            return cid
        self.cli("move", cid, "qa")
        if to == "qa":
            return cid
        c = F.load(cid)
        for role in ("qa", "security"):
            F.add_evidence(c, f"base-{role}", "NOT_RUN", actor=role)
        F.save(c)
        self.cli("move", cid, "review")
        return cid

    def ci(self, cid):  # o gate merge exige CI
        for check in ("ci-pr", "cross-platform"):
            self.cli("evidence", cid, "--check", check, "--status", "PASS", "--kind", "ci",
                     "--ref", "https://github.com/o/r/actions/runs/1")


class TestGates(Base):
    def test_1_agent_names_in_disguise_cannot_approve_merge(self):  # achado 1
        fake_github.install(self, by="juliopessan")
        cid = self.new_card("review")
        self.ci(cid)
        self.cli("delivery", cid, "--kind", "draft-pr", "--url", "https://github.com/o/r/pull/1")
        self.cli("gate", cid, "merge", "suspend")
        for by in ("Chief_of_Staff", "Ｑａ", "qa​", "chief‑of‑staff", "architect-",
                   " ", "​", "qa-bot", "Security", "PR Review", "pr_review", "BUILDER"):
            self.assertEqual(self.cli("gate", cid, "merge", "approve", "--by", by), 1, repr(by))
        self.assertEqual(F.load(cid)["gates"]["merge"], "suspended")
        self.assertEqual(self.cli("gate", cid, "merge", "approve", "--by", "juliopessan"), 0)

    def test_1b_allowlist_of_humans_applies_to_merge(self):
        os.environ["FACTORY_HUMANS"] = "julio, joana"
        ready = self.new_card()
        self.cli("gate", ready, "implementation", "suspend")
        self.assertEqual(self.cli("gate", ready, "implementation", "approve", "--by", "chief-of-staff"), 0)
        cid = self.new_card("review")
        self.ci(cid)
        self.cli("delivery", cid, "--kind", "draft-pr", "--url", "https://github.com/o/r/pull/1")
        self.cli("gate", cid, "merge", "suspend")
        fake_github.install(self, by="maria")  # mesclou de verdade, mas nao esta na allowlist
        self.assertEqual(self.cli("gate", cid, "merge", "approve", "--by", "maria"), 1)
        fake_github.install(self, by="julio")
        self.assertEqual(self.cli("gate", cid, "merge", "approve", "--by", "Julio"), 0)

    def test_10_gate_column_rules(self):  # achado 10
        cid = self.new_card()
        self.assertEqual(self.cli("gate", cid, "merge", "suspend"), 1)       # merge so em review
        self.assertEqual(self.cli("gate", cid, "release", "suspend"), 1)
        self.cli("gate", cid, "implementation", "suspend")
        self.assertEqual(self.cli("gate", cid, "implementation", "suspend"), 1)  # so suspende gate pendente
        self.cli("gate", cid, "implementation", "approve", "--by", "joana")
        self.assertEqual(self.cli("gate", cid, "implementation", "suspend"), 1)  # aprovado nao reseta
        self.cli("open", "--title", "b", "--request", "r", "--criterion", "c")
        self.assertEqual(self.cli("gate", "FF-002", "implementation", "suspend"), 1)  # backlog

    def test_10b_done_is_immutable(self):
        fake_github.install(self)
        cid = self.new_card("review")
        self.ci(cid)
        self.cli("delivery", cid, "--kind", "draft-pr", "--url", "https://github.com/o/r/pull/1")
        for g in ("merge", "release"):
            self.cli("gate", cid, g, "suspend"); self.cli("gate", cid, g, "approve", "--by", "joana")
        self.assertEqual(self.cli("move", cid, "done"), 0)
        self.assertEqual(self.cli("evidence", cid, "--check", "x", "--status", "FAIL"), 1)
        self.assertEqual(self.cli("rework", cid, "--reason", "x"), 1)
        self.assertEqual(self.cli("gate", cid, "release", "suspend"), 1)
        with self.assertRaises(F.FactoryError):
            F.block(F.load(cid), "x", "tentativa")
        self.assertEqual(F.load(cid)["column"], "done")


class TestEvidence(Base):
    def test_2_fail_of_one_role_is_not_erased_by_another(self):  # achado 2
        cid = self.new_card("qa")
        F.ingest(cid, {"card": cid, "role": "security", "checks": [{"check": "vuln", "status": "FAIL"}]})
        F.ingest(cid, {"card": cid, "role": "qa", "checks": [{"check": "vuln", "status": "PASS", "kind": "read", "ref": "c1"}]})
        self.assertEqual(F.outcome(F.load(cid)), "reprovado")
        F.ingest(cid, {"card": cid, "role": "security", "checks": [{"check": "VULN", "status": "PASS", "kind": "read", "ref": "c2"}]})
        self.assertNotEqual(F.outcome(F.load(cid)), "reprovado")  # o mesmo papel pode corrigir (nome normalizado)

    def test_2b_chief_can_override_fail(self):
        cid = self.new_card("qa")
        c = F.load(cid)
        F.add_evidence(c, "x", "FAIL", actor="qa")
        F.add_evidence(c, "x", "NOT_RUN", actor="chief-of-staff")
        self.assertEqual(F.outcome(c), "aceito-com-ressalvas")

    def test_3_role_forgery(self):  # achado 3
        cid = self.new_card("qa")
        with self.assertRaises(F.FactoryError):  # chief nao e fonte de relatorio
            F.ingest(cid, {"card": cid, "role": "chief-of-staff", "checks": [{"check": "a", "status": "PASS", "kind": "operator", "ref": "x"}]})
        self.assertEqual(self.cli("--actor", "qa", "evidence", cid, "--check", "a", "--status", "PASS", "--kind", "observed", "--ref", "https://x.io/1"), 1)
        self.assertEqual(self.cli("--actor", "desconhecido", "evidence", cid, "--check", "a", "--status", "PASS", "--ref", "x"), 1)
        self.assertEqual(self.cli("--actor", "qa", "evidence", cid, "--check", "a", "--status", "PASS", "--kind", "read", "--ref", "commit1"), 0)

    def test_5_delivery_kind_allowlist(self):  # achado 5
        cid = self.new_card("review")
        for kind in ("Merge", "MERGE", "merge ", "mer​ge", "squash-merge", "auto-merge", "pr merge", "x"):
            self.assertEqual(self.cli("delivery", cid, "--kind", kind, "--url", "https://x.io/1"), 1, repr(kind))
        for url in ("https://", "http://", "https:///x", "javascript:alert(1)", "x", "https://a b"):
            self.assertEqual(self.cli("delivery", cid, "--kind", "draft-pr", "--url", url), 1, url)
        self.assertEqual(self.cli("delivery", cid, "--kind", "Draft-PR", "--url", "https://github.com/o/r/pull/9"), 0)
        self.assertEqual(self.cli("delivery", cid, "--kind", "pr", "--url", "https://github.com/o/r/pull/9"), 1)  # sem CI
        self.cli("evidence", cid, "--check", "ci-pr", "--status", "PASS", "--kind", "ci",
                 "--ref", "https://github.com/o/r/actions/runs/1")
        self.cli("evidence", cid, "--check", "cross-platform", "--status", "PASS", "--kind", "ci",
                 "--ref", "https://github.com/o/r/actions/runs/1")
        self.assertEqual(self.cli("delivery", cid, "--kind", "pr", "--url", "https://github.com/o/r/pull/9"), 0)

    def test_6_product_tests_name_variants(self):  # achado 6
        c = F.load(self.new_card("qa"))
        for name in ("Product-Tests", "product_tests", "product-tests ", "PRODUCT TESTS", "Testes do Product Tests"):
            for kind in ("read", "operator"):
                self.assertEqual(F.add_evidence(c, name, "PASS", ref="algo", kind=kind), "NOT_RUN", (name, kind))

    def test_7_ref_and_url_validation(self):  # achado 7
        c = F.load(self.new_card("qa"))
        for ref in ("http://", "https://", "https:///x", "https:/x", " ", "javascript:x", "https://a b"):
            with self.assertRaises(F.FactoryError, msg=ref):
                F.add_evidence(c, "ci", "PASS", ref=ref, kind="ci")
        with self.assertRaises(F.FactoryError):
            F.add_evidence(c, "x", "PASS", ref="   ")
        with self.assertRaises(F.FactoryError):
            F.make_evidence("x", "PASS", ref=123)  # tipo errado, sem crash
        self.assertEqual(F.add_evidence(c, "ci", "PASS", ref="https://ci.example.com/run/1", kind="ci"), "PASS")

    def test_low_secret_in_evidence_is_rejected(self):
        c = F.load(self.new_card("qa"))
        with self.assertRaises(F.FactoryError):
            F.add_evidence(c, "x", "NOT_RUN", note="chave ghp_" + "a" * 36)


class TestIngest(Base):
    def test_12_ingest_is_atomic(self):  # achado 12
        cid = self.new_card("qa")
        before_trail = F.TRAIL.read_text()
        with self.assertRaises(F.FactoryError):
            F.ingest(cid, {"card": cid, "role": "qa", "checks": [
                {"check": "primeiro", "status": "FAIL", "note": "ok"},
                {"check": "segundo", "status": "PASS", "kind": "ci", "ref": "nope"}]})
        self.assertEqual(F.TRAIL.read_text(), before_trail)
        self.assertEqual(F.load(cid)["evidence"], [])

    def test_4_malformed_reports_raise_factoryerror_not_typeerror(self):  # achado 4
        cid = self.new_card("qa")
        bad = [None, [1], "x", 5, {"role": "qa", "card": cid, "checks": "abc"},
               {"role": "qa", "card": cid, "checks": None}, {"role": "qa", "card": cid, "checks": ["x"]},
               {"role": "qa", "card": cid, "findings": "x"}, {"role": "qa", "card": cid, "findings": None},
               {"role": "qa", "card": cid, "checks": [{"check": "a", "status": ["PASS"]}]},
               {"role": "qa", "card": cid, "checks": [{"check": "a", "status": "NOT_RUN", "kind": ["x"]}]},
               {"role": ["qa"], "card": cid}, {"role": {}, "card": cid},
               {"role": "qa", "card": cid, "checks": [{"check": "a", "status": "PASS", "kind": "ci", "ref": 123}]},
               {"role": "qa", "card": cid, "files_changed": ["a"]},
               {"role": "builder", "card": cid, "files_changed": [1]},
               {"role": "builder", "card": cid, "files_changed": "src/api/a.py"},
               {"role": "builder", "card": cid}, {"role": "builder", "card": cid, "files_changed": []},
               {"role": "qa"}, {"role": "qa", "card": None}, {"role": "qa", "card": "FF-999"}]
        for r in bad:
            with self.assertRaises(F.FactoryError, msg=repr(r)):
                F.ingest(cid, r)
        self.assertEqual(self.cli("ingest", cid, "--json", "{nao json"), 1)
        self.assertEqual(self.cli("ingest", cid, "--file", "/nonexistent/x.json"), 1)
        self.assertEqual(self.cli("ingest", cid, "--json", "[1]"), 1)

    def test_low_builder_must_declare_files_and_scope_is_checked(self):
        cid = self.new_card("build")
        r = F.ingest(cid, {"card": cid, "role": "builder", "files_changed": ["src/api/a.py", "SRC/API/b.py", ".github/workflows/x.yml", "CLAUDE.md"]})
        self.assertEqual(len(r["scope_violations"]), 2)
        self.assertEqual(F.outcome(F.load(cid)), "reprovado")


class TestPaths(Base):
    def test_8_plan_rejects_dangerous_paths(self):  # achado 8
        cid = self.new_card()
        self.cli("gate", cid, "implementation", "suspend")
        self.cli("gate", cid, "implementation", "approve", "--by", "joana")
        for bad in ("..", "../x", "/", "/etc", ".", "./", "*", "~", " ", "src/../factory/cards", "Factory/Cards/x",
                    "FACTORY/trail.jsonl", "FACTORY/specs", "FACTORY/reports", "FACTORY/dispatch.jsonl", "FACTORY/.lock",
                    "src/ui/../../.git", ".git/hooks", "src/*", "a:b", ",,", ""):
            self.assertEqual(self.cli("plan", cid, "--slice", f"backend:{bad}"), 1, repr(bad))
        self.assertEqual(F.load(cid)["slices"], [])

    def test_8b_overlap_is_canonical(self):
        for a, b in (("src/api", "src//api"), ("src/api", "src/./api"), ("./src", "src/api"), ("SRC", "src/ui"), ("src/api/x", "src/api")):
            self.assertTrue(F.overlaps(a, b), (a, b))
        self.assertFalse(F.overlaps("src/api", "src/apix"))
        self.assertTrue(F.overlaps("..", "src"))  # invalido nunca e 'disjunto'

    def test_8c_overlapping_slices_block_via_variants(self):
        cid = self.new_card()
        self.cli("gate", cid, "implementation", "suspend")
        self.cli("gate", cid, "implementation", "approve", "--by", "joana")
        self.cli("plan", cid, "--slice", "backend:src/api", "--slice", "frontend:src//api")
        self.assertEqual(F.load(cid)["column"], "blocked")

    def test_9_plan_only_while_ready(self):  # achado 9
        cid = self.new_card("build")
        self.assertEqual(self.cli("plan", cid, "--slice", "backend:src", "--slice", "frontend:ui2"), 1)
        self.assertEqual(F.load(cid)["slices"], [{"owner": "backend", "paths": ["src/api/"]}])

    def test_scope_violations_canonical(self):
        c = F.load(self.new_card("build", ("backend:src/api/",)))
        for bad in (" ../x", "src/api/../../x", "SRC/API/../../.claude/x", "src\\..\\.git/config", "Factory/cards/a", ".MCP.json",
                    ".GitHub/workflows/ci.yml", "claude.md", "src/apix/a"):
            self.assertTrue(F.scope_violations(c, [bad]), bad)
        self.assertEqual(F.scope_violations(c, ["src/api/a.py", "./src/api/sub/b.py", "SRC/API/c.py"]), [])


class TestTrail(Base):
    def make_trail(self):
        cid = self.new_card("qa")
        for i in range(4):
            c = F.load(cid); F.add_evidence(c, f"c{i}", "NOT_RUN"); F.save(c)
        return cid

    def test_11_truncation_detected_with_anchor(self):  # achado 11
        self.make_trail()
        head = F.verify_trail()["head"]
        self.assertTrue(F.verify_trail(anchor=head)["ok"])
        lines = F.TRAIL.read_text().splitlines()
        F.TRAIL.write_text("\n".join(lines[:-2]) + "\n")  # truncar o final
        self.assertTrue(F.verify_trail()["ok"])            # sem ancora nao da para saber...
        self.assertFalse(F.verify_trail(anchor=head)["ok"])  # ...com ancora externa, da

    def test_11b_deleted_or_emptied_trail_with_cards(self):
        self.make_trail()
        F.TRAIL.write_text("")
        self.assertFalse(F.verify_trail()["ok"])
        F.TRAIL.unlink()
        self.assertFalse(F.verify_trail()["ok"])

    def test_11c_garbage_line_is_tamper_not_traceback(self):
        self.make_trail()
        with F.TRAIL.open("a") as f:
            f.write('{"ts": "x", "card": "FF-001", "act')
        r = F.verify_trail()
        self.assertFalse(r["ok"])
        self.assertEqual(self.cli("verify-trail"), 1)
        with self.assertRaises(F.FactoryError):  # e nao escreve em cima de trilha corrompida
            F.trail("FF-001", "x", "evento")

    def test_11d_hmac_prevents_recomputed_chain(self):
        os.environ["FACTORY_TRAIL_KEY"] = "segredo-fora-do-alcance-dos-agentes"
        self.make_trail()
        self.assertTrue(F.verify_trail()["ok"])
        rows = [json.loads(l) for l in F.TRAIL.read_text().splitlines()]
        prev, out = "", []
        for r in rows:  # atacante sem a chave refaz a cadeia com sha256 simples
            r["detail"] = "forjado" if r["event"] == "evidence" else r["detail"]
            core = {k: v for k, v in r.items() if k not in ("prev", "hash")}
            import hashlib
            r["prev"] = prev
            r["hash"] = hashlib.sha256((prev + json.dumps(core, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
            prev = r["hash"]; out.append(json.dumps(r, ensure_ascii=False))
        F.TRAIL.write_text("\n".join(out) + "\n")
        self.assertFalse(F.verify_trail()["ok"])

    def test_11e_strict_rejects_stripped_hashes(self):
        self.make_trail()
        rows = [json.loads(l) for l in F.TRAIL.read_text().splitlines()]
        F.TRAIL.write_text("\n".join(json.dumps({k: v for k, v in r.items() if k not in ("prev", "hash")}) for r in rows) + "\n")
        self.assertTrue(F.verify_trail()["ok"])            # legado e tolerado por padrao
        self.assertFalse(F.verify_trail(strict=True)["ok"])  # --strict nao tolera

    def test_low_next_id_never_reuses_ids(self):
        self.cli("open", "--title", "a", "--request", "r", "--criterion", "c")
        (F.CARDS / "FF-001.json").unlink()
        self.cli("open", "--title", "b", "--request", "r", "--criterion", "c")
        self.assertTrue((F.CARDS / "FF-002.json").exists())

    def test_low_corrupt_card_does_not_paralyze(self):
        self.new_card()
        (F.CARDS / "FF-777.json").write_text("{lixo")
        self.assertEqual(self.cli("board"), 0)
        self.assertEqual(self.cli("open", "--title", "x", "--request", "r", "--criterion", "c"), 0)
        self.assertIn("FF-777", F.corrupt_cards())
        self.assertEqual(self.cli("show", "FF-777"), 1)

    def test_low_invalid_card_id_is_rejected(self):
        for bad in ("../../etc/passwd", "FF-1/../x", "ff-001", "", "FF-"):
            with self.assertRaises(F.FactoryError, msg=bad):
                F.load(bad)


class TestMcpRobustness(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()) / "factory"
        self.env = {**os.environ, "FACTORY_HOME": str(self.home)}

    def rpc(self, raw_lines):
        r = subprocess.run([sys.executable, str(MCP_PY)], input="\n".join(raw_lines) + "\n", capture_output=True,
                           text=True, env=self.env, timeout=60)
        return r.returncode, [json.loads(l) for l in r.stdout.splitlines() if l.strip()], r.stderr

    @staticmethod
    def call(i, name, args):
        return json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})

    def test_4_server_survives_malformed_calls(self):  # achado 4
        msgs = [self.call(1, "factory_ingest_report", {"id": "FF-001", "report": a}) for a in
                ("abc", None, [1], {"role": "qa", "checks": "abc"}, {"role": ["qa"]})]
        msgs += [self.call(10, "factory_scope_check", {"id": "FF-001", "paths": [1]}),
                 self.call(11, "factory_scope_check", {"id": "FF-001", "paths": None}),
                 self.call(12, "factory_card", {"id": 5}), self.call(13, "factory_card", None),
                 self.call(14, "factory_trail", {"limit": -1}), self.call(15, "factory_trail", {"limit": "x"}),
                 "[1]", "5", '"x"', "null", '{"jsonrpc":"2.0","id":20,"method":"tools/call","params":[1]}',
                 '{"jsonrpc":"2.0","id":21,"method":"tools/call","params":{"name":"factory_board","arguments":[1]}}',
                 self.call(99, "factory_board", {})]
        rc, out, err = self.rpc(msgs)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(out[-1]["id"], 99)  # ainda responde depois de tudo
        self.assertFalse(out[-1]["result"].get("isError", False))
        errs = [m for m in out if m.get("id") in (10, 11, 12, 13, 20, 21) or str(m.get("id")) == "1"]
        self.assertTrue(all(("error" in m) or m["result"].get("isError") for m in errs))

    def test_low_oversized_message_is_rejected_and_server_survives(self):
        big = "x" * 1_200_000
        rc, out, err = self.rpc([big, self.call(7, "factory_board", {})])
        self.assertEqual(rc, 0)
        self.assertEqual(out[0]["error"]["code"], -32600)
        self.assertEqual(out[-1]["id"], 7)

    def test_3_mcp_rejects_chief_role(self):
        subprocess.run([sys.executable, str(ROOT / "factory" / "factory.py"), "open", "--title", "t", "--request", "r",
                        "--criterion", "c"], env=self.env, check=True, capture_output=True)
        rc, out, _ = self.rpc([self.call(1, "factory_ingest_report", {"id": "FF-001", "report": {
            "card": "FF-001", "role": "chief-of-staff", "checks": [{"check": "a", "status": "PASS", "kind": "operator", "ref": "x"}]}})])
        self.assertTrue(out[0]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
