"""FF-009: revert_side_effects restaura do HEAD; efeito colateral em stage tambem sai."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "factory"))
import openwiki_driver as D  # noqa: E402
from test_openwiki_driver import make_repo  # noqa: E402

WORKFLOW = ".github/workflows/openwiki-update.yml"


class TestStagedSideEffects(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, True)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout

    def revert(self):
        return {e["path"]: e["action"] for e in D.revert_side_effects(str(self.repo), {})}

    def test_staged_change_goes_back_to_head(self):
        (self.repo / "CLAUDE.md").write_text("# Calc\n\nefeito\n")
        self.git("add", "CLAUDE.md")
        self.assertEqual(self.revert(), {"CLAUDE.md": "reverted"})
        self.assertEqual((self.repo / "CLAUDE.md").read_text(), "# Calc\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_added_files_leave_index_and_disk(self):
        (self.repo / WORKFLOW).parent.mkdir(parents=True)
        (self.repo / WORKFLOW).write_text("on: push\n")
        (self.repo / "AGENTS.md").write_text("x\n")
        self.git("add", "AGENTS.md", WORKFLOW)
        (self.repo / "AGENTS.md").write_text("x\ny\n")  # estado AM
        self.assertEqual(self.revert(), {"AGENTS.md": "reverted", WORKFLOW: "reverted"})
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertFalse((self.repo / ".github").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_staged_deletion_is_restored(self):
        self.git("rm", "-q", "CLAUDE.md")
        self.assertEqual(self.revert(), {"CLAUDE.md": "reverted"})
        self.assertEqual((self.repo / "CLAUDE.md").read_text(), "# Calc\n")
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
