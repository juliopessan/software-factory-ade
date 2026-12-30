"""Executa o mapa da fabrica, do open ao done, no CLI real.

Um comando publicado em factory.py sem passo no mapa falha.
"""
import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
MAP = ROOT / "docs" / "specs" / "factory-map.json"
import sys
sys.path.insert(0, str(ROOT / "factory"))
import factory as F  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
import fake_github  # noqa: E402


def published_commands():
    parser = F.build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("factory.py sem subcomandos")


def load_map():
    data = json.loads(MAP.read_text(encoding="utf-8"))
    if not isinstance(data.get("paths"), list) or not data["paths"]:
        raise AssertionError("factory-map.json precisa de paths")
    return data


class TestFactoryMap(unittest.TestCase):
    def setUp(self):
        fake_github.install(self, proof=True)
        fake_github.origin(self)
        proved = [{"id": "tests/test_orders.py::TestOrders.test_devolve_400", "status": "passed"}]
        ci = mock.patch.object(F, "ci_tests", return_value=proved)  # a leitura do CI esta em test_proof
        ci.start()
        self.addCleanup(ci.stop)
        self.tmp = Path(tempfile.mkdtemp())
        repo = mock.patch.object(F, "REPO", self.tmp)  # wiki-clean nunca pode achar um worktree real
        repo.start()
        self.addCleanup(repo.stop)
        F.ROOT, F.LOCK, F.DISPATCH = self.tmp, self.tmp / ".lock", self.tmp / "dispatch.jsonl"
        F.CARDS, F.SPECS, F.REPORTS, F.TRAIL = (self.tmp / "cards", self.tmp / "specs",
                                                self.tmp / "reports", self.tmp / "trail.jsonl")

    def latest(self):
        cards = sorted(p.stem for p in F.CARDS.glob("*.json"))
        self.assertTrue(cards, "nenhum card aberto")
        return cards[-1]

    def test_comando_publicado_esta_no_mapa(self):
        data = load_map()
        published = published_commands()
        listed = set(data["commands"])
        used = set()
        for path in data["paths"]:
            for step in path["steps"]:
                run = step["run"]
                used.add(run[2] if run[0] == "--actor" else run[0])
        self.assertEqual(sorted(published - listed), [])
        self.assertEqual(sorted(listed - published), [])
        self.assertEqual(sorted(published - used), [])

    def test_cada_passo_roda_no_cli(self):
        data = load_map()
        ids = [p["id"] for p in data["paths"]]
        self.assertEqual(len(ids), len(set(ids)))
        for path in data["paths"]:
            self.setUp()
            cid = ""
            for n, step in enumerate(path["steps"], 1):
                if "config" in step:
                    (F.ROOT / "config.json").write_text(json.dumps(step["config"]), encoding="utf-8")
                report_path = ""
                if "report" in step:
                    body = json.loads(json.dumps(step["report"]).replace("{id}", cid))
                    report_file = F.ROOT / f"report-{n}.json"
                    report_file.write_text(json.dumps(body), encoding="utf-8")
                    report_path = str(report_file)
                args = [a.replace("{id}", cid).replace("{report}", report_path) for a in step["run"]]
                where = f"{path['id']} passo {n}: {args}"
                rc = F.main(args)
                expect = step["expect"]
                self.assertEqual(rc, expect["rc"], where)
                if args[0] == "open" and rc == 0:
                    cid = self.latest()
                if any(k in expect for k in ("column", "gate", "blocked")):
                    card = F.load(cid or self.latest())
                    if "column" in expect:
                        self.assertEqual(card["column"], expect["column"], where)
                    for name, state in (expect.get("gate") or {}).items():
                        self.assertEqual(card["gates"][name], state, where)
                    if "blocked" in expect:
                        self.assertIn(expect["blocked"], card.get("blocked_reason") or "", where)


if __name__ == "__main__":
    unittest.main()
