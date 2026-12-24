"""Regressao da revisao de 21/12/2026: um teste por furo reproduzido nos gates, hooks, onda e worktree."""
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
from test_factory import Base  # noqa: E402
from test_redteam_hooks import HookCase, git_repo  # noqa: E402

RUN = "https://github.com/o/r/actions/runs/1"
PR = "https://github.com/o/r/pull/1"
SECRET = "ghp_" + "a" * 36


class Cycle(Base):
    def in_qa(self, slices=("backend:src/api/",)):
        cid = self.ready_approved(slices)
        self.run_cli("move", cid, "build")
        self.run_cli("move", cid, "qa")
        return cid

    def report(self, cid, role, *checks, **extra):
        return F.ingest(cid, {"card": cid, "role": role, "checks": list(checks), **extra})

    def approve_merge(self, cid):
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", PR), 0)
        self.run_cli("gate", cid, "merge", "suspend")
        for check in ("ci-pr", "cross-platform"):
            self.run_cli("evidence", cid, "--check", check, "--status", "PASS", "--kind", "ci",
                         "--ref", "https://github.com/o/r/actions/runs/1")
        self.assertEqual(self.run_cli("gate", cid, "merge", "approve", "--by", "joana"), 0)


class TestRounds(Cycle):
    def full_pass(self, cid):
        self.report(cid, "qa", {"check": "product-tests", "status": "PASS", "kind": "ci", "ref": RUN})
        self.report(cid, "security", {"check": "segredos", "status": "PASS", "kind": "read", "ref": "c1"})

    def test_1_rework_drops_merge_approval_and_old_evidence(self):
        cid = self.in_qa()
        self.full_pass(cid)
        self.run_cli("move", cid, "review")
        self.approve_merge(cid)
        self.assertEqual(F.outcome(F.load(cid)), "aceito")
        self.run_cli("rework", cid, "--reason", "mudar codigo")
        c = F.load(cid)
        self.assertEqual((c["gates"]["merge"], c["gates"]["release"], c["gates"]["implementation"]), ("pending", "pending", "approved"))
        self.assertEqual(F.outcome(c), "aceito-com-ressalvas")         # PASS da rodada anterior nao conta
        self.run_cli("move", cid, "qa")
        self.assertEqual(self.run_cli("move", cid, "review"), 1)
        self.report(cid, "qa", {"check": "product-tests", "status": "PASS", "kind": "ci", "ref": RUN})
        self.assertEqual(self.run_cli("move", cid, "review"), 1)       # falta o security desta rodada
        self.report(cid, "security", {"check": "segredos", "status": "PASS", "kind": "read", "ref": "c2"})
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        self.run_cli("evidence", cid, "--check", "ci-pr", "--status", "PASS", "--kind", "ci", "--ref", RUN)
        self.run_cli("evidence", cid, "--check", "cross-platform", "--status", "PASS", "--kind", "ci", "--ref", RUN)
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "pr", "--url", PR), 0)  # entrega sai antes do merge no GitHub
        self.assertEqual(self.run_cli("move", cid, "done"), 1)                           # done continua exigindo merge humano
        self.assertEqual(F.outcome(F.load(cid)), "aceito")

    def test_1b_old_fail_survives_rework_until_same_role_redoes_it(self):
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "criterio", "status": "FAIL"})
        self.run_cli("rework", cid, "--reason", "falhou")
        self.run_cli("move", cid, "qa")
        self.full_pass(cid)
        self.assertEqual(self.run_cli("move", cid, "review"), 1)       # o criterio que falhou nao foi reavaliado
        self.report(cid, "qa", {"check": "criterio", "status": "PASS", "kind": "read", "ref": "c2"})
        self.assertEqual(self.run_cli("move", cid, "review"), 0)

    def test_1c_opened_pr_survives_rework(self):
        cid = self.in_qa()
        self.report(cid, "integrations", {"check": "draft-pr", "status": "PASS", "kind": "observed", "ref": PR})
        self.run_cli("rework", cid, "--reason", "x")
        self.run_cli("move", cid, "qa")
        self.full_pass(cid)
        self.assertEqual(F.outcome(F.load(cid)), "aceito")

    def test_2_review_requires_qa_and_security(self):
        cid = self.in_qa()
        for role in (None, "qa", "security"):
            if role:
                self.report(cid, role, {"check": f"leitura-{role}", "status": "NOT_RUN"})
            self.assertEqual(self.run_cli("move", cid, "review"), 0 if role == "security" else 1, role)

    def test_3_fail_blocks_review_and_merge_gate_waits_for_review(self):
        cid = self.in_qa()
        self.assertEqual(self.run_cli("gate", cid, "merge", "suspend"), 1)
        self.verified(cid)
        self.report(cid, "qa", {"check": "criterio", "status": "FAIL"})
        self.assertEqual(self.run_cli("move", cid, "review"), 1)

    def test_4_opened_pr_is_not_proof_of_the_product(self):
        cid = self.in_qa()
        self.report(cid, "integrations", {"check": "draft-pr", "status": "PASS", "kind": "observed", "ref": PR})
        self.assertEqual(F.outcome(F.load(cid)), "aceito-com-ressalvas")

    def test_9_corrected_scope_replaces_the_scope_fail(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        F.ingest(cid, {"card": cid, "role": "builder", "files_changed": ["README.md"]})
        self.assertEqual(F.outcome(F.load(cid)), "reprovado")
        with mock.patch.object(F, "card_changes", return_value=["src/api/orders.py"]):  # nunca o git deste clone
            F.ingest(cid, {"card": cid, "role": "builder", "files_changed": ["src/api/orders.py"]})
        self.assertNotEqual(F.outcome(F.load(cid)), "reprovado")
        with self.assertRaises(F.FactoryError):                        # o builder continua sem declarar PASS
            F.ingest(cid, {"card": cid, "role": "builder", "files_changed": ["src/api/a.py"],
                           "checks": [{"check": "escopo-do-builder", "status": "PASS", "ref": "x"}]})

    def test_10_wave_respects_cards_in_progress(self):
        a = self.ready_approved()
        b = self.ready_approved(("backend:src/api/orders.py",))
        c = self.ready_approved(("frontend:src/ui/",))
        self.run_cli("move", a, "build")
        self.assertEqual([x["id"] for x in F.compute_wave()], [c])
        self.assertNotIn(b, [x["id"] for x in F.compute_wave()])

    def test_11_replan_requires_a_new_plan(self):
        cid = self.in_qa()
        self.run_cli("replan", cid, "--reason", "faltou fatia")
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve")
        self.assertEqual(self.run_cli("move", cid, "build"), 1)
        self.assertEqual(F.load(cid)["replans"][0]["slices"][0]["paths"], ["src/api/"])   # historico preservado

    def test_12_factory_code_and_hooks_allowed_only_via_explicit_slices_never_state(self):
        cid = self.open_card()
        self.run_cli("triage", cid)
        self.run_cli("gate", cid, "implementation", "suspend")
        self.run_cli("gate", cid, "implementation", "approve")
        for bad in ("factory/cards/", "Factory/Cards/FF-001.json", "factory/trail.jsonl", "factory/.lock", ".git/config"):
            self.assertEqual(self.run_cli("plan", cid, "--slice", f"backend:{bad}"), 1, bad)
        self.assertEqual(self.run_cli("plan", cid, "--slice", "backend:factory/,.claude/,.cursor/,.github/"), 0)
        c = F.load(cid)
        self.assertEqual(F.scope_violations(c, ["factory/factory.py", ".claude/hooks/bash_guard.py", ".cursor/hooks/adapt.py", ".github/workflows/ci.yml"]), [])
        for state_file in ("factory/cards/FF-001.json", "factory/trail.jsonl", "factory/specs/FF-001.md", "factory/reports/FF-001.md", "factory/.lock"):
            self.assertTrue(F.scope_violations(c, [state_file]), state_file)


class TestSecretsNeverReachDisk(Cycle):
    def on_disk(self):
        return [str(p) for p in self.tmp.rglob("*") if p.is_file() and SECRET in p.read_text(encoding="utf-8")]

    def test_8_open_removes_the_secret_and_triage_blocks(self):
        for kw in ({"title": SECRET}, {"request": f"use {SECRET}"}, {"criteria": (f"responde com {SECRET}",)}):
            cid = self.open_card(**kw)
            self.run_cli("triage", cid)
            self.assertIn("segredo", F.load(cid)["blocked_reason"])
        self.assertEqual(self.on_disk(), [])

    def test_8b_reports_and_free_text_are_refused(self):
        cid = self.in_qa()
        with self.assertRaises(F.FactoryError):
            self.report(cid, "security", findings=[{"severity": "high", "where": "", "text": SECRET}])
        self.assertEqual(self.run_cli("rework", cid, "--reason", SECRET), 1)
        self.assertEqual(self.run_cli("replan", cid, "--reason", SECRET), 1)
        self.assertEqual(F.load(cid)["column"], "qa")
        self.assertEqual(self.on_disk(), [])

    def test_8c_ordinary_hyphenated_words_are_not_secrets(self):
        self.assertIsNone(F.STRONG_SECRET_RE.search("task-de-atualizacao-da-documentacao"))
        self.assertIsNotNone(F.STRONG_SECRET_RE.search("chave=sk-" + "a" * 24))


class TestHooksFailClosed(HookCase):
    def test_5_broken_factory_module_closes_every_guard(self):
        copy = Path(tempfile.mkdtemp()) / "r"
        shutil.copytree(ROOT / ".claude", copy / ".claude")
        (copy / "factory").mkdir()
        (copy / "factory" / "factory.py").write_text("def quebrado(:\n", encoding="utf-8")
        env = {**self.env, "CLAUDE_PROJECT_DIR": str(copy), "FACTORY_HOME": str(copy / "factory")}
        for name, payload in (("bash_guard.py", {"tool_input": {"command": "git merge x"}}),
                              ("scope_guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(copy / "a")}}),
                              ("prompt_guard.py", {"prompt": "oi"}), ("session_start.py", {})):
            r = subprocess.run([sys.executable, str(copy / ".claude/hooks" / name)], input=json.dumps(payload),
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0 if name == "session_start.py" else 2, (name, r.stderr))

    def test_5b_settings_turn_any_guard_crash_into_a_block(self):
        s = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]
        cmds = [h["command"] for ev in ("UserPromptSubmit", "PreToolUse") for m in s[ev] for h in m["hooks"]]
        self.assertEqual(len(cmds), 3)
        for c in cmds:
            self.assertTrue(c.endswith("|| exit 2"), c)

    def test_6_state_is_protected_in_any_case(self):
        home = ROOT / "factory"
        for p in ("Cards/FF-001.json", "TRAIL.jsonl", "Reports/x.md", "cards/FF-001.json"):
            rc = self.run_hook("scope_guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(home / p)}, "cwd": str(ROOT)})[0]
            self.assertEqual(rc, 2, p)
            self.assertEqual(self.bash(f"echo x > factory/{p}"), 2, p)
        self.assertEqual(self.bash("rm -rf .GIT"), 2)
        self.assertEqual(self.bash("rm -rf Factory"), 2)

    def test_7_every_way_to_push_main_is_refused(self):
        d = git_repo("trabalho")
        for c in ("git push origin heads/main", "git push origin trabalho:heads/main", "git push origin trabalho:refs/heads/main",
                  "git push --all origin", "git push --al origin", "git push --branches origin", "git push --b origin"):
            self.assertEqual(self.bash(c, cwd=d), 2, c)
        for c in ("git push -u origin trabalho", "git push origin factory/heads-main", "git push --porcelain origin trabalho"):
            self.assertEqual(self.bash(c, cwd=d), 0, c)


@unittest.skipIf(os.name == "nt", "wt.sh: coberto em macOS e Linux")
class TestWorktreeAndIds(unittest.TestCase):
    def setUp(self):
        self.top = Path(os.path.realpath(tempfile.mkdtemp()))
        self.origin, self.repo = self.top / "origin.git", self.top / "loja"
        self.env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        shutil.copytree(ROOT / "factory", self.repo / "factory", ignore=shutil.ignore_patterns("__pycache__", "*.jsonl", ".lock", "FF-*"))
        (self.repo / ".gitignore").write_text("factory/cards/*.json\nfactory/trail.jsonl\nfactory/.lock\n__pycache__/\n")
        self.git("add", "-A"); self.git("commit", "-qm", "base")
        self.git("remote", "add", "origin", str(self.origin)); self.git("push", "-q", "origin", "main")

    def git(self, *a, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                              check=True, capture_output=True, text=True).stdout.strip()

    def wt(self, *a):
        return subprocess.run(["bash", str(self.repo / "factory/wt.sh"), *a], capture_output=True, text=True, env=self.env)

    def open(self):
        return subprocess.run([sys.executable, str(self.repo / "factory/factory.py"), "open", "--title", "t", "--request", "r",
                               "--criterion", "c"], capture_output=True, text=True, env=self.env).stdout.strip()

    def test_13_four_digit_card_and_fresh_base(self):
        self.git("commit", "-q", "--allow-empty", "-m", "FF-999: antigo")
        self.git("push", "-q", "origin", "main")
        other = self.top / "outro"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True)
        self.git("commit", "-q", "--allow-empty", "-m", "novo na main remota", cwd=other)
        self.git("push", "-q", "origin", "main", cwd=other)
        cid = self.open()
        self.assertEqual(cid, "FF-1000")
        r = self.wt("add", cid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.git("log", "-1", "--format=%s", f"factory/{cid}"), "novo na main remota")

    def test_14_new_clone_does_not_reuse_ids_from_history(self):
        self.git("commit", "-q", "--allow-empty", "-m", "Merge pull request #2 from o/factory/FF-007")
        self.assertEqual(self.open(), "FF-008")

    def test_15_folder_of_another_project_is_left_alone(self):
        cid = self.open()
        foreign = self.top / "wt" / cid
        foreign.mkdir(parents=True)
        (foreign / "x").write_text("de outro projeto")
        r = self.wt("add", cid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.top / "wt" / f"loja-{cid}").is_dir())
        self.assertEqual(self.wt("rm", cid).returncode, 0)
        self.assertFalse((self.top / "wt" / f"loja-{cid}").exists())
        self.assertTrue((foreign / "x").exists())

    def test_15b_failure_leaves_no_orphan_branch(self):
        cid = self.open()
        (self.top / "wt" / f"loja-{cid}").mkdir(parents=True)
        self.assertEqual(self.wt("add", cid).returncode, 3)
        self.assertEqual(self.git("branch", "--list", "factory/*"), "")


if __name__ == "__main__":
    unittest.main()
