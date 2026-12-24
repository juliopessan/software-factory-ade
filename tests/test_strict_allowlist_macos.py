"""FF-005: /tmp e um link para /private/tmp no macOS; a regra de nao listar /tmp precisa valer com o realpath."""
import sys
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / ".claude" / "hooks"
TABLE = HOOKS / "strict_allowlist.json"


@unittest.skipUnless(TABLE.exists(), "patch protegido (strict_allowlist.json) nao aplicado")
class TmpListingWithRealpath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(HOOKS))
        import bash_guard  # noqa: E402
        cls.bg = bash_guard

    def test_macos_private_tmp_is_listing(self):
        roots = {"/tmp", "/var/tmp", "/private/tmp", "/private/var/tmp"}
        for p in ("/private/tmp", "/private/var/tmp", "/private/tmp/claude-0", "/private/tmp/claude-0/s", "/tmp/claude-501"):
            self.assertTrue(self.bg._is_tmp_listing(p, roots), p)

    def test_named_files_are_not_listing(self):
        roots = {"/tmp", "/var/tmp", "/private/tmp", "/private/var/tmp"}
        for p in ("/private/tmp/x.json", "/tmp/body.md", "/private/tmp/claude-0/s/abc/scratchpad/x"):
            self.assertFalse(self.bg._is_tmp_listing(p, roots), p)


if __name__ == "__main__":
    unittest.main()
