"""Um teste por brecha: comentarios do Copilot no PR 56 e guards com entrada ilegivel (21/12/2026)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
from test_factory_gates import Cycle, TestWorktreeAndIds, PR, RUN  # noqa: E402

HOOKS = ROOT / ".claude" / "hooks"
ADAPT = ROOT / ".cursor" / "hooks" / "adapt.py"
ENV = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
ENV.pop("FACTORY_BASH_MODE", None)
BAD_INPUTS = (b"", b"{nao json", b"[]", b"null", b'"x"', b"\xff")
KEY = "sk-" + "a" * 24
WEAK = "abc123xyz"


def run(script, stdin, *args):
    return subprocess.run([sys.executable, str(script), *args], input=stdin, capture_output=True, env=ENV, timeout=60)


class TestUnreadableInput(unittest.TestCase):
    def test_guards_refuse(self):
        for name in ("bash_guard.py", "prompt_guard.py", "scope_guard.py"):
            for raw in BAD_INPUTS:
                self.assertEqual(run(HOOKS / name, raw).returncode, 2, f"{name} {raw!r}")

    def test_session_start_stays_tolerant(self):
        self.assertEqual(run(HOOKS / "session_start.py", b"{nao json").returncode, 0)

    def test_cursor_adapter_refuses(self):
        for event, key, expected in (("beforeShellExecution", "permission", "deny"), ("preToolUse", "permission", "deny"),
                                     ("beforeSubmitPrompt", "continue", False)):
            for raw in (b"", b"{nao json", b"[]"):
                out = json.loads(run(ADAPT, raw, event).stdout)
                self.assertEqual(out.get(key), expected, f"{event} {raw!r}")


class TestSplitKey(unittest.TestCase):
    def guard(self, command):
        payload = {"tool_input": {"command": command}, "cwd": str(ROOT)}
        return run(HOOKS / "bash_guard.py", json.dumps(payload).encode()).returncode

    def test_key_split_between_arguments(self):
        self.assertEqual(self.guard("printf %s%s sk-ant-abcdefgh ijklmnopqrstuvwx"), 2)

    def test_hyphenated_word_is_not_a_key(self):
        self.assertEqual(self.guard("echo task-de-atualizacao-da-documentacao-geral"), 0)


class TestReviewEvidence(Cycle):
    def checks(self, cid):
        self.report(cid, "qa", {"check": "criterios", "status": "PASS", "kind": "read", "ref": "c1"})
        self.report(cid, "security", {"check": "segredos", "status": "PASS", "kind": "read", "ref": "c1"})

    def test_reports_made_before_the_code_do_not_count(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        self.checks(cid)
        self.run_cli("move", cid, "qa")
        self.assertEqual(self.run_cli("move", cid, "review"), 1)
        self.checks(cid)
        self.assertEqual(self.run_cli("move", cid, "review"), 0)

    def test_product_pass_from_integrations_expires_on_rework(self):
        cid = self.in_qa()
        self.report(cid, "integrations", {"check": "product-tests", "status": "PASS", "kind": "observed", "ref": RUN})
        self.run_cli("rework", cid, "--reason", "mudou o codigo")
        self.run_cli("move", cid, "qa")
        self.checks(cid)
        self.assertEqual(F.outcome(F.load(cid)), "aceito-com-ressalvas")

    def test_report_shows_expired_pass_as_not_run(self):
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "product-tests", "status": "PASS", "kind": "ci", "ref": RUN})
        self.run_cli("rework", cid, "--reason", "x")
        self.run_cli("report", cid)
        text = (F.REPORTS / f"{cid}.md").read_text(encoding="utf-8")
        current = text.split("## Evidencia")[1].split("##")[0]
        self.assertIn("product-tests: **NOT_RUN**", current)
        self.assertNotIn("product-tests: **PASS**", current)


class TestScopeFail(Cycle):
    def build(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        return cid

    def builder(self, cid, *files, changed):
        with mock.patch.object(F, "card_changes", return_value=changed, create=True):
            self.report(cid, "builder", {"check": "local", "status": "NOT_RUN"}, files_changed=list(files))

    def scope(self, cid):
        return next(e["status"] for e in F.effective(F.load(cid)) if e["check"] == "escopo-do-builder")

    def test_fail_stays_while_the_branch_still_has_the_file(self):
        cid = self.build()
        self.builder(cid, "README.md", changed=["README.md"])
        self.builder(cid, "src/api/orders.py", changed=["README.md", "src/api/orders.py"])
        self.assertEqual(self.scope(cid), "FAIL")

    def test_fail_stays_when_git_cannot_tell(self):
        cid = self.build()
        self.builder(cid, "README.md", changed=None)
        self.builder(cid, "src/api/orders.py", changed=None)
        self.assertEqual(self.scope(cid), "FAIL")

    def test_fail_stays_when_the_branch_shows_no_change(self):
        cid = self.build()
        self.builder(cid, "README.md", changed=["README.md"])
        self.builder(cid, "src/api/orders.py", changed=[])
        self.assertEqual(self.scope(cid), "FAIL")

    def test_clean_branch_clears_and_is_renewed_after_rework(self):
        cid = self.build()
        self.builder(cid, "README.md", changed=["README.md"])
        self.builder(cid, "src/api/orders.py", changed=["src/api/orders.py"])
        self.assertEqual(self.scope(cid), "PASS")
        self.run_cli("move", cid, "qa")
        self.run_cli("rework", cid, "--reason", "x")
        self.assertEqual(self.scope(cid), "NOT_RUN")
        self.builder(cid, "src/api/orders.py", changed=["src/api/orders.py"])
        self.assertEqual(self.scope(cid), "PASS")


class TestCardChanges(unittest.TestCase):
    """card_changes contra um git de verdade: commit, alteracao local, arquivo novo e worktree."""
    def setUp(self):
        self.top = Path(os.path.realpath(tempfile.mkdtemp()))
        self.repo, self.tree = self.top / "loja", self.top / "wt"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        self.commit(self.repo, "base.txt")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("worktree", "add", "-q", "-b", "factory/FF-001", str(self.tree))
        patcher = mock.patch.object(F, "REPO", self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *a, cwd=None):
        subprocess.run(["git", "-C", str(cwd or self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                       check=True, capture_output=True)

    def commit(self, cwd, name):
        (cwd / name).write_text("x")
        self.git("add", name, cwd=cwd)
        self.git("commit", "-qm", name, cwd=cwd)

    def test_sees_commit_local_edit_and_new_file(self):
        self.commit(self.tree, "feito.txt")
        (self.tree / "base.txt").write_text("mudou")
        (self.tree / "novo.txt").write_text("n")
        self.assertEqual(F.card_changes("FF-001"), ["base.txt", "feito.txt", "novo.txt"])

    def test_branch_without_worktree(self):
        self.commit(self.tree, "feito.txt")
        self.git("worktree", "remove", str(self.tree))
        self.assertEqual(F.card_changes("FF-001"), ["feito.txt"])

    def test_missing_branch_is_unknown(self):
        self.assertIsNone(F.card_changes("FF-002"))


class TestSecretsOnDisk(Cycle):
    def disk(self):
        return "".join(p.read_text(encoding="utf-8") for p in F.ROOT.rglob("*") if p.is_file() and p.name != ".lock")

    def test_strong_key_after_line_break_is_refused(self):
        cid = self.in_qa()
        with self.assertRaises(F.FactoryError):
            self.report(cid, "security", {"check": "x", "status": "NOT_RUN"}, findings=[{"text": "x\n" + KEY}])
        self.assertNotIn(KEY, self.disk())

    def test_simple_password_is_masked_in_reports(self):
        cid = self.in_qa()
        self.report(cid, "security", {"check": "x", "status": "NOT_RUN", "note": "senha=" + WEAK},
                    findings=[{"text": "vi senha: " + WEAK + " no arquivo"}])
        self.assertNotIn(WEAK, self.disk())
        self.assertIn("[removido]", self.disk())

    def test_simple_password_is_masked_in_commands(self):
        cid = self.in_qa()
        self.assertEqual(self.run_cli("followup", cid, "--add", "senha=" + WEAK), 0)
        self.assertEqual(self.run_cli("evidence", cid, "--check", "a", "--status", "NOT_RUN", "--note", "senha=" + WEAK), 0)
        self.assertEqual(self.run_cli("rework", cid, "--reason", "senha=" + WEAK), 0)
        self.assertNotIn(WEAK, self.disk())

    def test_ordinary_wording_is_untouched(self):
        cid = self.in_qa()
        text = "token: ausente; header Authorization usa token: Bearer; api_key: str"
        self.report(cid, "security", {"check": "x", "status": "NOT_RUN"}, findings=[{"text": text}])
        self.assertIn(text, self.disk())


@unittest.skipIf(os.name == "nt", "wt.sh: coberto em macOS e Linux")
class TestWorktreeRemote(TestWorktreeAndIds):
    def test_unreachable_origin_creates_nothing(self):
        cid = self.open()
        self.git("remote", "set-url", "origin", str(self.top / "nao-existe.git"))
        # base explicita nao passa pelo fetch: so o ls-remote barra
        for args in (("main",), ()):
            with self.subTest(base=args):
                r = self.wt("add", cid, *args)
                self.nothing_created(r, cid)
                self.assertIn("nao foi possivel consultar o origin", r.stderr)

    def config_base(self, base):
        path = self.repo / "factory/config.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "base_branch": base}), encoding="utf-8")

    def nothing_created(self, r, cid):
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(self.git("branch", "--list", "factory/*"), "")
        self.assertFalse((self.top / "wt" / f"loja-{cid}").exists())

    def test_failed_fetch_does_not_use_the_stale_ref(self):
        cid = self.open()
        self.git("update-ref", "-d", "refs/heads/main", cwd=self.origin)
        self.assertTrue(self.git("rev-parse", "refs/remotes/origin/main"))
        r = self.wt("add", cid)
        self.nothing_created(r, cid)
        self.assertIn("nao foi possivel atualizar origin/main", r.stderr)

    def test_configured_base_that_does_not_resolve_is_not_replaced_by_main(self):
        cid = self.open()
        self.git("remote", "remove", "origin")
        for base in ("origin/main", "develop"):
            with self.subTest(base=base):
                self.config_base(base)
                r = self.wt("add", cid)
                self.nothing_created(r, cid)
                self.assertIn(f"a base {base} nao existe", r.stderr)
                self.assertIn(f"factory/wt.sh add {cid} main", r.stderr)
                self.assertIn("base_branch", r.stderr)
        r = self.wt("add", cid, "main")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_explicit_base_that_does_not_exist_creates_nothing(self):
        cid = self.open()
        r = self.wt("add", cid, "nao-existe")
        self.nothing_created(r, cid)
        self.assertIn("a base nao-existe nao existe", r.stderr)

    def test_single_branch_refspec_still_gets_fresh_base(self):
        self.git("config", "remote.origin.fetch", "+refs/heads/outra:refs/remotes/origin/outra")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        other = self.top / "outro"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True)
        self.git("commit", "-q", "--allow-empty", "-m", "novo na main remota", cwd=other)
        self.git("push", "-q", "origin", "main", cwd=other)
        cid = self.open()
        self.assertEqual(self.wt("add", cid).returncode, 0)
        self.assertEqual(self.git("log", "-1", "--format=%s", f"factory/{cid}"), "novo na main remota")


del TestWorktreeAndIds, Cycle  # nao recoleta as classes importadas

if __name__ == "__main__":
    unittest.main()
