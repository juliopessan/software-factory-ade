"""FF-009 bloco B: evidencia antiga, credencial em URL e perdao de violacao de escopo."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import test_gates_pr60 as X  # noqa: E402

VALUE = "abcd" + "efgh"
ENCODED = "%61bc" + "123xyz"
NAME = "to" + "ken"
RUN = "https://ci.example/run"
URLS = [f"{RUN}?{NAME}={VALUE}",
        f"{RUN}?{NAME}={ENCODED}",
        f"{RUN}?%74oken={VALUE}",
        f"{RUN}#access_{NAME}={VALUE}",
        f"{RUN}?next=https%3A%2F%2Fx%3F{NAME}%3D{VALUE}",
        f"{RUN}?next=https://x?{NAME}={VALUE}"]
CLEAN = [f"{RUN}?page=2", "https://github.com/o/r/pull/1#issuecomment-1", f"{RUN}?q=is%3Apr+{NAME}"]
TWO = ("backend:src/api/", "docs:openwiki/")


class TestLegacyRows(X.Case):
    def test_old_row_without_column_does_not_erase_a_fail(self):
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "criterio", "status": "FAIL"})
        self.run_cli("rework", cid, "--reason", "x")
        self.report(cid, "qa", {"check": "criterio", "status": "PASS", "kind": "read", "ref": "c"})
        card = F.load(cid)
        for row in card["evidence"]:
            row.pop("column", None)
        F.save(card)
        self.run_cli("move", cid, "qa")
        self.assertEqual(self.status(cid, "criterio"), "FAIL")
        self.report(cid, "qa", {"check": "criterio", "status": "PASS", "kind": "read", "ref": "c2"})
        self.assertEqual(self.status(cid, "criterio"), "PASS")


class TestUrlCredentials(X.Case):
    def test_refused_as_ref_and_delivery_url(self):
        cid = self.in_qa()
        for url in URLS:
            with self.subTest(url=url):
                self.assertEqual(self.run_cli("evidence", cid, "--check", "a", "--status", "PASS",
                                              "--kind", "ci", "--ref", url), 1)
                with self.assertRaises(F.FactoryError):
                    self.report(cid, "qa", {"check": "a", "status": "PASS", "kind": "ci", "ref": url})
        for role in ("qa", "security"):
            self.report(cid, role, {"check": f"l-{role}", "status": "NOT_RUN"})
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        for url in URLS:
            with self.subTest(url=url):
                self.assertEqual(self.run_cli("delivery", cid, "--kind", "comment", "--url", url), 1)
        self.assertEqual(F.load(cid)["delivery"], [])

    def test_masked_in_free_text_before_reaching_disk(self):
        cid = self.in_qa()
        for url in URLS:
            self.report(cid, "security", {"check": "x", "status": "NOT_RUN", "note": f"ver {url}"},
                        findings=[{"text": f"achado {url}"}], summary=url)
            self.run_cli("evidence", cid, "--check", "y", "--status", "NOT_RUN", "--note", url)
        disk = self.disk()
        self.assertIn("[removido]", disk)
        for value in (VALUE, ENCODED):
            self.assertNotIn(value, disk)

    def test_ordinary_urls_are_untouched(self):
        cid = self.in_qa()
        for url in CLEAN:
            with self.subTest(url=url):
                self.assertEqual(F.mask_secrets(url), url)
                self.assertEqual(self.run_cli("evidence", cid, "--check", "a", "--status", "PASS",
                                              "--kind", "ci", "--ref", url), 0)


class TestScopeForgiveness(X.Case):
    def build_two(self):
        cid = self.ready_approved(TWO)
        self.run_cli("move", cid, "build")
        return cid

    def docs(self, cid, status, *pages):
        self.run_cli("move", cid, "qa")
        self.report(cid, "docs", {"check": "openwiki-update", "status": status, "kind": "read", "ref": "r"},
                    files_changed=list(pages))
        self.run_cli("rework", cid, "--reason", "x")

    def violate_then_retry(self, cid, page, between):
        self.builder(cid, page, changed=[page])
        between()
        self.builder(cid, "src/api/a.py", changed=[page, "src/api/a.py"])
        return self.status(cid, "escopo-do-builder")

    def test_masked_path_keeps_the_violation(self):
        cid = self.build_two()
        page = f"openwiki/{NAME}=abc" + "123xyz.md"
        self.assertEqual(self.violate_then_retry(cid, page, lambda: None), "FAIL")
        self.assertNotIn("123xyz", self.disk())

    def test_docs_not_run_or_other_page_does_not_forgive(self):
        for status, page in (("NOT_RUN", "openwiki/a.md"), ("PASS", "openwiki/b.md")):
            with self.subTest(status=status, page=page):
                cid = self.build_two()
                got = self.violate_then_retry(cid, "openwiki/a.md", lambda: self.docs(cid, status, page))
                self.assertEqual(got, "FAIL")

    def test_docs_pass_on_the_same_page_forgives(self):
        cid = self.build_two()
        got = self.violate_then_retry(cid, "openwiki/a.md", lambda: self.docs(cid, "PASS", "openwiki/a.md"))
        self.assertEqual(got, "PASS")

    def replan(self, cid):
        self.run_cli("replan", cid, "--reason", "y")
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve")
        self.run_cli("plan", cid, "--slice", TWO[0], "--slice", TWO[1])
        self.run_cli("move", cid, "build")

    def test_replan_does_not_forgive_what_stays_forbidden(self):
        cid = self.build_two()
        got = self.violate_then_retry(cid, "openwiki/a.md", lambda: self.replan(cid))
        self.assertEqual(got, "FAIL")
        self.builder(cid, "src/api/a.py", changed=["src/api/a.py"])
        self.assertEqual(self.status(cid, "escopo-do-builder"), "PASS")

    def test_chief_of_staff_replacement_clears_the_history(self):
        cid = self.build_two()

        def replace():
            self.run_cli("evidence", cid, "--check", "escopo-do-builder", "--status", "NOT_RUN")
        self.assertNotEqual(self.violate_then_retry(cid, "openwiki/a.md", replace), "FAIL")


if __name__ == "__main__":
    unittest.main()
