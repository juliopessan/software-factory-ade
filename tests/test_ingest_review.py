"""Cobertura (files_reviewed) e posicao (findings[].where) no ingest de pr-review (FF-002).

Contrato assumido: F.ingest(card_id, report, actor=None, diff=None), onde `diff` e o texto de um
diff unificado. Com diff informado, o ingest levanta FactoryError se (2) files_reviewed nao cobre
todos os arquivos do diff ou (3) um where "arquivo:linha" cai fora dos hunks do diff.

A parte protegida (factory/factory.py, factory/mcp_server.py) e aplicada por humano depois.
Enquanto `ingest` nao aceitar `diff`, os testes que dependem dela sao pulados (skipUnless);
os de schema rodam sempre.
"""
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import factory as F  # noqa: E402

HAS_DIFF = "diff" in inspect.signature(F.ingest).parameters
NEEDS = unittest.skipUnless(HAS_DIFF, "ingest ainda sem parametro diff (parte protegida de FF-002 nao aplicada)")

DIFF = """diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -10,2 +10,3 @@
 x
+y
 z
diff --git a/src/b.py b/src/b.py
--- a/src/b.py
+++ b/src/b.py
@@ -1,1 +1,2 @@
 a
+b
"""


class SchemaTests(unittest.TestCase):
    def test_schema_declares_files_reviewed(self):
        schema = json.loads((ROOT / "docs/specs/agent-report.schema.json").read_text(encoding="utf-8"))
        prop = schema["properties"]["files_reviewed"]
        self.assertEqual(prop["type"], "array")
        self.assertEqual(prop["items"], {"type": "string"})
        self.assertFalse(schema["additionalProperties"])


class IngestReview(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        F.ROOT, F.LOCK, F.DISPATCH = self.tmp, self.tmp / ".lock", self.tmp / "dispatch.jsonl"
        F.CARDS, F.SPECS, F.REPORTS, F.TRAIL = (self.tmp / "cards", self.tmp / "specs",
                                                self.tmp / "reports", self.tmp / "trail.jsonl")
        F.main(["open", "--title", "t", "--request", "r", "--criterion", "c"])
        self.cid = sorted(p.stem for p in F.CARDS.glob("*.json"))[-1]

    def report(self, reviewed, where=None):
        r = {"role": "pr-review", "card": self.cid, "files_reviewed": reviewed,
             "checks": [{"check": "revisao", "status": "NOT_RUN", "kind": "read"}]}
        if where:
            r["findings"] = [{"severity": "low", "where": where, "text": "x"}]
        return r

    def ingest(self, report):
        return F.ingest(self.cid, report, diff=DIFF)

    def evidence_count(self):
        return len(F.load(self.cid)["evidence"])

    @NEEDS
    def test_full_coverage_ok(self):
        self.ingest(self.report(["src/a.py", "src/b.py"]))
        self.assertEqual(self.evidence_count(), 1)

    @NEEDS
    def test_missing_file_refused_and_nothing_written(self):
        with self.assertRaises(F.FactoryError):
            self.ingest(self.report(["src/a.py"]))
        self.assertEqual(self.evidence_count(), 0)

    @NEEDS
    def test_missing_files_reviewed_refused(self):
        r = self.report([])
        del r["files_reviewed"]
        with self.assertRaises(F.FactoryError):
            self.ingest(r)

    @NEEDS
    def test_finding_inside_diff_ok(self):
        self.ingest(self.report(["src/a.py", "src/b.py"], where="src/a.py:11"))

    @NEEDS
    def test_finding_line_outside_hunk_refused(self):
        with self.assertRaises(F.FactoryError):
            self.ingest(self.report(["src/a.py", "src/b.py"], where="src/a.py:99"))
        self.assertEqual(self.evidence_count(), 0)

    @NEEDS
    def test_finding_file_outside_diff_refused(self):
        with self.assertRaises(F.FactoryError):
            self.ingest(self.report(["src/a.py", "src/b.py"], where="src/c.py:1"))


if __name__ == "__main__":
    unittest.main()
