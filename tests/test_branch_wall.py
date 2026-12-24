"""A parede da main e o que o CI exige dela. Sem rede: o JSON e a entrada."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import branch_wall as W  # noqa: E402


def wall(**extra):
    rules = [
        {"type": "pull_request", "parameters": {"required_approving_review_count": 1}},
        {"type": "non_fast_forward"},
        {"type": "deletion"},
        {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": name} for name in W.REQUIRED_CHECKS]}},
    ]
    rules.extend(extra.get("more") or [])
    return rules


class TestBranchWall(unittest.TestCase):
    def test_active_wall_has_no_gap(self):
        self.assertEqual(W.gaps(wall()), [])

    def test_empty_rules_name_every_hole(self):
        found = W.gaps([])
        self.assertIn("main nao exige pull request", found)
        self.assertIn("main permite force-push", found)
        self.assertIn("main permite apagar a branch", found)
        self.assertIn("main nao exige checks de status", found)

    def test_solo_operator_with_zero_approvals_is_a_wall(self):
        rules = wall()
        rules[0]["parameters"]["required_approving_review_count"] = 0
        self.assertEqual(W.gaps(rules), [])

    def test_approval_count_must_be_a_number_and_checks_must_be_complete(self):
        rules = wall()
        del rules[0]["parameters"]["required_approving_review_count"]
        rules[3]["parameters"]["required_status_checks"] = [{"context": "travas"}]
        found = W.gaps(rules)
        self.assertIn("main nao declara quantas aprovacoes o pull request exige", found)
        self.assertIn("checks obrigatorios ausentes: factory-tests, product-tests", found)

    def test_boolean_approval_count_is_rejected(self):
        rules = wall()
        rules[0]["parameters"]["required_approving_review_count"] = True
        self.assertIn("main nao declara quantas aprovacoes o pull request exige", W.gaps(rules))

    def test_cli_fails_closed_on_empty_and_passes_on_the_wall(self):
        empty = Path(tempfile.mkdtemp()) / "empty.json"
        empty.write_text("[]", encoding="utf-8")
        self.assertEqual(W.main(["--rules", str(empty)]), 1)
        full = empty.with_name("full.json")
        full.write_text(json.dumps(wall()), encoding="utf-8")
        self.assertEqual(W.main(["--rules", str(full)]), 0)

    def test_unreadable_rules_fail(self):
        self.assertEqual(W.main(["--rules", "/nonexistent/rules.json"]), 1)
        bad = Path(tempfile.mkdtemp()) / "bad.json"
        bad.write_text("{", encoding="utf-8")
        self.assertEqual(W.main(["--rules", str(bad)]), 1)


if __name__ == "__main__":
    unittest.main()
