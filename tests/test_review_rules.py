import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import review_rules as rr  # noqa: E402


def ids(paths, f=None):
    out = rr.rules_for(paths, f) if f else rr.rules_for(paths)
    return [r["id"] for r in out]


class ReviewRulesTest(unittest.TestCase):
    def tmp(self, content):
        p = Path(tempfile.mkdtemp()) / "r.json"
        p.write_text(content if isinstance(content, str) else json.dumps(content))
        return p

    def test_real_file_has_min_rules(self):
        self.assertGreaterEqual(len(rr.load_rules()), 3)

    def test_match_api(self):
        self.assertEqual(ids(["src/api/orders.py"]), ["API-001", "API-002"])

    def test_match_ui_nested(self):
        self.assertEqual(ids(["src/ui/a/b.js"]), ["UI-001"])

    def test_no_match(self):
        self.assertEqual(ids(["README.md", "src/apix/a.py"]), [])

    def test_dot_slash(self):
        self.assertEqual(ids(["./src/ui/index.html"]), ["UI-001"])

    def test_order_stable_no_dup(self):
        r = ids(["tests/t.py", "src/api/a.py", "src/api/b.py", "./src/api/a.py"])
        self.assertEqual(r, ["API-001", "API-002", "TEST-001"])

    def test_double_star_middle(self):
        f = self.tmp({"rules": [{"id": "X-1", "glob": "a/**/b.py", "text": "t"}]})
        self.assertEqual(ids(["a/b.py"], f), ["X-1"])
        self.assertEqual(ids(["a/x/y/b.py"], f), ["X-1"])
        self.assertEqual(ids(["a/x/c.py"], f), [])

    def test_star_not_cross_slash(self):
        f = self.tmp({"rules": [{"id": "X-1", "glob": "a/*.py", "text": "t"}]})
        self.assertEqual(ids(["a/b.py"], f), ["X-1"])
        self.assertEqual(ids(["a/c/b.py"], f), [])

    def test_malformed(self):
        for bad in ["{nao json", "[]", '{"rules": 3}',
                    '{"rules": [{"id": "A"}]}', '{"rules": [1]}']:
            with self.assertRaises(rr.RulesError):
                rr.rules_for(["a"], self.tmp(bad))
        with self.assertRaises(rr.RulesError):
            rr.rules_for(["a"], Path("/nonexistent/r.json"))

    def test_duplicate_id(self):
        f = self.tmp({"rules": [{"id": "A", "glob": "a", "text": "t"},
                                {"id": "A", "glob": "b", "text": "t"}]})
        with self.assertRaisesRegex(rr.RulesError, "duplicado"):
            rr.rules_for(["a"], f)

    def test_main_prints_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(rr.main(["src/ui/x.js"]), 0)
        self.assertEqual([r["id"] for r in json.loads(buf.getvalue())], ["UI-001"])


if __name__ == "__main__":
    unittest.main()
