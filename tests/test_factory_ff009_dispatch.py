"""FF-009 item 5: relatorio sem despacho registrado gera aviso, nunca bloqueio."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
import factory as F  # noqa: E402


def stamp(hour):
    return f"2026-12-22T{hour:02d}:00:00+00:00"


class TestDispatchWarning(unittest.TestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        patcher = mock.patch.multiple(
            F, ROOT=home, LOCK=home / ".lock", DISPATCH=home / "dispatch.jsonl", CARDS=home / "cards",
            SPECS=home / "specs", REPORTS=home / "reports", TRAIL=home / "trail.jsonl", REPO=home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.at(1, "open", "--title", "t", "--request", "r", "--criterion", "c")

    def at(self, hour, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(F, "now", return_value=stamp(hour)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = F.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def ingest(self, role="qa"):
        body = {"role": role, "card": "FF-001", "checks": [{"check": "leitura", "status": "NOT_RUN"}]}
        rc, out, err = self.at(9, "ingest", "FF-001", "--json", json.dumps(body))
        self.assertEqual(rc, 0, err)
        return json.loads(out), err  # stdout continua JSON puro

    def dispatch(self, hour, event="start", role="qa"):
        with F.DISPATCH.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": f"2026-12-22T{hour:02d}:00:00.500+00:00", "event": event,
                                "agent_type": role}) + "\n")

    def assert_warned(self, result, err):
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("AVISO:", err)
        self.assertIn("dispatch_missing", F.TRAIL.read_text())
        self.assertEqual(result["recorded"], [{"check": "leitura", "status": "NOT_RUN"}])

    def assert_quiet(self, result, err):
        self.assertNotIn("warnings", result)
        self.assertNotIn("AVISO:", err)
        self.assertNotIn("dispatch_missing", F.TRAIL.read_text())

    def test_missing_file_warns_without_blocking(self):
        result, err = self.ingest()
        self.assert_warned(result, err)
        self.assertIn("neste host", result["warnings"][0])

    def test_no_record_for_the_role_warns(self):
        self.dispatch(2, role="security")
        self.assert_warned(*self.ingest())

    def test_start_is_enough(self):
        self.dispatch(2)
        self.assert_quiet(*self.ingest())

    def test_stop_is_enough(self):
        self.dispatch(2, event="stop")
        self.assert_quiet(*self.ingest())

    def test_dispatch_before_the_rework_does_not_count(self):
        self.dispatch(2)
        with mock.patch.object(F, "now", return_value=stamp(3)):
            F.trail("FF-001", "chief-of-staff", "rework", "de novo")
        self.assert_warned(*self.ingest())

    def test_corrupted_lines_are_skipped(self):
        F.DISPATCH.write_bytes(b'\xff\nnao e json\n[1]\n{"agent_type": "qa", "event": "start", "ts": 5}\n')
        self.assert_warned(*self.ingest())
        self.dispatch(2)
        self.assertNotIn("warnings", self.ingest()[0])

    def test_unreadable_record_stays_silent_and_rc_zero(self):
        F.DISPATCH.mkdir()
        self.assert_quiet(*self.ingest())


if __name__ == "__main__":
    unittest.main()
