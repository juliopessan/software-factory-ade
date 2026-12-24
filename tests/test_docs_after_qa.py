"""Agente de docs (OpenWiki) apos o QA: regra deterministica no CLI."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        fake_github.branch(self)
        self.tmp = Path(tempfile.mkdtemp())
        F.ROOT, F.LOCK, F.DISPATCH = self.tmp, self.tmp / ".lock", self.tmp / "dispatch.jsonl"
        F.CARDS, F.SPECS, F.REPORTS, F.TRAIL = (self.tmp / "cards", self.tmp / "specs", self.tmp / "reports", self.tmp / "trail.jsonl")
        (self.tmp / "config.json").write_text(json.dumps({"docs_after_qa": True, "wiki_dir": "openwiki"}))

    def cli(self, *a):
        return F.main(list(a))

    def card(self, to="qa", slices=("backend:src/api/", "docs:openwiki/")):
        self.cli("open", "--title", "t", "--request", "r", "--criterion", "c")
        cid = sorted(p.stem for p in F.CARDS.glob("*.json"))[-1]
        self.cli("triage", cid)
        self.cli("gate", cid, "implementation", "suspend")
        self.cli("gate", cid, "implementation", "approve", "--by", "joana")
        self.cli("plan", cid, *[x for s in slices for x in ("--slice", s)])
        if to != "ready-planned":
            self.cli("move", cid, "build")
            self.cli("move", cid, "qa")
        return cid

    def qa(self, cid):
        F.ingest(cid, {"card": cid, "role": "security", "checks": [{"check": "segredos", "status": "NOT_RUN"}]})
        F.ingest(cid, {"card": cid, "role": "qa", "checks": [{"check": "lido", "status": "PASS", "kind": "read", "ref": "commit abc"}]})

    def docs(self, cid, status="PASS", files=("openwiki/index.md",)):
        return F.ingest(cid, {"card": cid, "role": "docs", "files_changed": list(files),
                              "checks": [{"check": "openwiki-update", "status": status, "kind": "read",
                                          "ref": "openwiki_finish: 2 paginas" if status == "PASS" else ""}]})


class TestDocsAfterQa(Base):
    def test_plan_requires_docs_slice(self):
        self.cli("open", "--title", "t", "--request", "r", "--criterion", "c")
        self.cli("triage", "FF-001")
        self.cli("gate", "FF-001", "implementation", "suspend")
        self.cli("gate", "FF-001", "implementation", "approve", "--by", "joana")
        self.assertEqual(self.cli("plan", "FF-001", "--slice", "backend:src/api/"), 1)
        self.assertEqual(self.cli("plan", "FF-001", "--slice", "backend:src/api/", "--slice", "docs:wiki/"), 1)  # pasta errada
        self.assertEqual(self.cli("plan", "FF-001", "--slice", "backend:src/api/", "--slice", "docs:OpenWiki/"), 0)  # canonico

    def test_review_requires_docs_evidence_after_qa(self):
        cid = self.card()
        self.qa(cid)
        self.assertEqual(self.cli("move", cid, "review"), 1)  # sem docs
        self.docs(cid)
        self.assertEqual(self.cli("move", cid, "review"), 0)

    def test_qa_after_docs_invalidates_docs(self):
        cid = self.card()
        self.qa(cid)
        self.docs(cid)
        c = F.load(cid)
        for e in c["evidence"]:  # QA mais novo que o docs
            if e["by"] == "qa":
                e["ts"] = "2999-01-01T00:00:00+00:00"
        F.save(c)
        self.assertEqual(self.cli("move", cid, "review"), 1)
        self.docs(cid)  # docs de novo (agora mais novo)
        c = F.load(cid); c["evidence"][-1]["ts"] = "2999-01-02T00:00:00+00:00"; F.save(c)
        self.assertEqual(self.cli("move", cid, "review"), 0)

    def test_qa_after_docs_in_same_second_invalidates_docs(self):
        cid = self.card()
        self.docs(cid)
        self.qa(cid)
        c = F.load(cid)
        same_ts = "2026-12-19T12:00:00+00:00"
        for e in c["evidence"]:
            e["ts"] = same_ts
        F.save(c)
        self.assertEqual(self.cli("move", cid, "review"), 1)

    def test_client_agent_after_docs_invalidates_docs(self):
        cid = self.card()
        self.qa(cid)
        self.docs(cid)
        F.ingest(cid, {"card": cid, "role": "client-agent", "checks": [
            {"check": "client-agent", "status": "NOT_RUN", "note": "sem screenshot"}]})
        self.assertEqual(self.cli("move", cid, "review"), 1)
        self.docs(cid)
        self.assertEqual(self.cli("move", cid, "review"), 0)

    def test_only_role_docs_satisfies_the_gate(self):
        cid = self.card()
        self.qa(cid)
        F.ingest(cid, {"card": cid, "role": "qa", "checks": [{"check": "openwiki-update", "status": "PASS", "kind": "read", "ref": "x"}]})
        c = F.load(cid); F.add_evidence(c, "openwiki-update", "PASS", ref="x", actor="chief-of-staff"); F.save(c)
        self.assertEqual(self.cli("move", cid, "review"), 1)

    def test_docs_report_only_while_in_qa(self):
        cid = self.card(to="ready-planned")
        with self.assertRaises(F.FactoryError):
            self.docs(cid)  # card ainda em ready
        self.cli("move", cid, "build")
        with self.assertRaises(F.FactoryError):
            self.docs(cid)  # em build: o docs ainda nao atua
        self.cli("move", cid, "qa")
        self.docs(cid)

    def test_docs_scope_is_the_wiki_slice_only(self):
        cid = self.card()
        r = self.docs(cid, files=("openwiki/a.md", "openwiki/sub/b.md"))
        self.assertEqual(r["scope_violations"], [])
        r = self.docs(cid, files=("openwiki/a.md", "src/api/orders.py", ".claude/settings.json", "README.md"))
        self.assertEqual(len(r["scope_violations"]), 3)
        self.assertEqual(F.outcome(F.load(cid)), "reprovado")  # escopo-do-docs FAIL

    def test_builder_cannot_touch_the_wiki(self):
        cid = self.card(to="build") if False else self.card(to="ready-planned")
        self.cli("move", cid, "build")
        r = F.ingest(cid, {"card": cid, "role": "builder", "files_changed": ["src/api/a.py", "openwiki/index.md"]})
        self.assertEqual(len(r["scope_violations"]), 1)

    def test_docs_can_pass_by_reading_but_never_ci(self):
        cid = self.card()
        with self.assertRaises(F.FactoryError):
            F.ingest(cid, {"card": cid, "role": "docs", "checks": [{"check": "openwiki-update", "status": "PASS", "kind": "ci", "ref": "https://ci.io/1"}]})
        with self.assertRaises(F.FactoryError):  # PASS sem ref
            F.ingest(cid, {"card": cid, "role": "docs", "checks": [{"check": "openwiki-update", "status": "PASS", "kind": "read"}]})

    def test_openwiki_unavailable_is_explicit_not_run_and_still_unblocks_review(self):
        cid = self.card()
        self.qa(cid)
        F.ingest(cid, {"card": cid, "role": "docs", "checks": [{"check": "openwiki-update", "status": "NOT_RUN", "note": "OpenWiki indisponivel"}]})
        self.assertEqual(self.cli("move", cid, "review"), 0)
        self.assertEqual(F.outcome(F.load(cid)), "aceito-com-ressalvas")

    def test_docs_fail_blocks_acceptance(self):
        cid = self.card()
        self.qa(cid)
        F.ingest(cid, {"card": cid, "role": "docs", "checks": [{"check": "openwiki-update", "status": "FAIL", "note": "openwiki_finish recusou"}]})
        self.assertEqual(F.outcome(F.load(cid)), "reprovado")

    def test_wave_ignores_docs_slices_for_disjointness(self):
        ids = []
        for i in range(3):
            self.cli("open", "--title", f"t{i}", "--request", "r", "--criterion", "c")
            cid = f"FF-{i + 1:03d}"
            self.cli("triage", cid)
            self.cli("gate", cid, "implementation", "suspend")
            self.cli("gate", cid, "implementation", "approve", "--by", "joana")
            self.cli("plan", cid, "--slice", f"backend:src/mod{i}/", "--slice", "docs:openwiki/")
            ids.append(cid)
        self.assertEqual([c["id"] for c in F.compute_wave()], ids)  # todos tem docs:openwiki/, mas isso nao bloqueia a onda

    def test_scope_check_by_owner_for_real_git_status(self):
        cid = self.card()
        # caminhos "reais" de um worktree depois de uma execucao do OpenWiki: wiki + arquivos de setup
        real = ["openwiki/index.md", "openwiki/.claims/a.json", "AGENTS.md", "CLAUDE.md", ".github/workflows/openwiki-update.yml"]
        self.assertEqual(self.cli("scope-check", cid, "--owner", "docs", *real[:2]), 0)
        self.assertEqual(self.cli("scope-check", cid, "--owner", "docs", *real), 1)
        self.assertEqual(self.cli("scope-check", cid, "--not-owner", "docs", "openwiki/index.md"), 1)  # builder nao escreve na wiki

    def test_without_config_the_rule_is_off(self):
        (self.tmp / "config.json").unlink()
        self.assertFalse(F.config()["docs_after_qa"])
        cid = self.card(slices=("backend:src/api/",))
        self.qa(cid)
        self.assertEqual(self.cli("move", cid, "review"), 0)


if __name__ == "__main__":
    unittest.main()
