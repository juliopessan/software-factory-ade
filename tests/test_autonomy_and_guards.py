"""Testes da autonomia ate o PR pronto (gh pr ready, cards de governanca) e fechamento dos 5 furos do bash_guard."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ROOT / ".claude" / "hooks"
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402
from test_factory_gates import Cycle  # noqa: E402


def run_hook(name, payload, env=None):
    base_env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    base_env.pop("FACTORY_BASH_MODE", None)
    r = subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(payload), capture_output=True,
                       text=True, env=env or base_env, timeout=60)
    return r.returncode, r.stdout, r.stderr


def guard(cmd, role="qa", strict=True, cwd=None):
    payload = {"tool_input": {"command": cmd}, "cwd": str(cwd or ROOT).replace("\\", "/")}
    if strict:
        payload.update(agent_id="a1", agent_type=role)
    return run_hook("bash_guard.py", payload)[0]


class TestFullAutonomyUntilMerge(Cycle):
    def test_factory_builds_cards_in_factory_claude_and_github_without_touching_state(self):
        cid = self.ready_approved(("backend:factory/,.claude/", "integrations:.github/", "docs:openwiki/"))
        self.assertEqual(self.run_cli("move", cid, "build"), 0)
        ok_files = ["factory/factory.py", ".claude/hooks/bash_guard.py", ".github/workflows/ci.yml"]
        r = F.ingest(cid, {"card": cid, "role": "builder", "files_changed": ok_files,
                           "checks": [{"check": "local", "status": "NOT_RUN"}]})
        self.assertEqual(r["scope_violations"], [])
        # estado da Factory e .git continuam proibidos mesmo com fatia `factory/`
        bad_state = F.ingest(cid, {"card": cid, "role": "builder",
                                   "files_changed": ["factory/cards/FF-001.json", "factory/trail.jsonl", ".git/config"],
                                   "checks": [{"check": "local", "status": "NOT_RUN"}]})
        self.assertEqual(len(bad_state["scope_violations"]), 3)

    def test_scope_guard_allows_card_worktree_writes_to_claude_and_factory_code_only_when_sliced(self):
        fh = Path(tempfile.mkdtemp()) / "factory"
        work = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "-b", "factory/FF-010", str(work)], check=True)
        (fh / "cards").mkdir(parents=True)
        card = {"id": "FF-010", "column": "build",
                "slices": [{"owner": "backend", "paths": ["factory/", ".claude/", ".github/"]},
                           {"owner": "docs", "paths": ["openwiki/"]}]}
        (fh / "cards" / "FF-010.json").write_text(json.dumps(card), encoding="utf-8")
        env = {**os.environ, "FACTORY_HOME": str(fh), "CLAUDE_PROJECT_DIR": str(ROOT)}
        for allowed in ("factory/factory.py", ".claude/hooks/bash_guard.py", ".github/workflows/ci.yml"):
            rc, _, err = run_hook("scope_guard.py",
                                  {"tool_name": "Write", "tool_input": {"file_path": str(work / allowed)}, "cwd": str(work)}, env)
            self.assertEqual(rc, 0, f"{allowed}: {err}")
        for denied in ("factory/cards/FF-010.json", "factory/trail.jsonl", "factory/specs/FF-010.md",
                       "factory/reports/FF-010.md", "src/api/orders.py"):
            rc, _, _ = run_hook("scope_guard.py",
                                {"tool_name": "Write", "tool_input": {"file_path": str(work / denied)}, "cwd": str(work)}, env)
            self.assertEqual(rc, 2, denied)

    def test_delivery_and_pr_ready_run_before_human_merge_and_only_budget_asks_in_terminal(self):
        s = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(s["permissions"]["ask"], ["Bash(python3 factory/factory.py budget *)"])
        self.assertIn("Bash(gh pr ready *)", s["permissions"]["allow"])
        self.assertEqual(guard("gh pr ready 63", strict=False), 0)
        self.assertEqual(guard("gh pr ready 63", role="integrations", strict=True), 0)
        for role in ("qa", "security", "pr-review", "builder", "docs"):
            self.assertEqual(guard("gh pr ready 63", role=role, strict=True), 2, role)
        # gh pr create sem --draft e gh pr merge continuam negados
        self.assertEqual(guard("gh pr create --title x --body y", strict=False), 2)
        self.assertEqual(guard("gh pr merge 63", strict=False), 2)
        self.assertEqual(guard("gh pr merge 63", role="integrations", strict=True), 2)

        cid = self.in_qa()
        self.report(cid, "qa", {"check": "product-tests", "status": "PASS", "kind": "ci",
                                "ref": "https://github.com/o/r/actions/runs/1"})
        self.report(cid, "security", {"check": "segredos", "status": "PASS", "kind": "read", "ref": "c1"})
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        fake_github.install(self, by="juliopessan")
        self.assertEqual(self.run_cli("evidence", cid, "--check", "ci-pr", "--status", "PASS", "--kind", "ci",
                                      "--ref", "https://github.com/o/r/actions/runs/1"), 0)
        self.assertEqual(self.run_cli("evidence", cid, "--check", "cross-platform", "--status", "PASS", "--kind", "ci",
                                      "--ref", "https://github.com/o/r/actions/runs/1"), 0)
        # entrega (PR promovido a pronto) registrada em review ANTES do gate merge humano
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "pr", "--url", "https://github.com/o/r/pull/64"), 0)
        self.assertEqual(self.run_cli("gate", cid, "merge", "suspend"), 0)
        self.assertEqual(self.run_cli("move", cid, "done"), 1)  # ainda aguarda merge humano no GitHub
        self.assertEqual(self.run_cli("gate", cid, "merge", "approve", "--by", "juliopessan"), 0)
        self.assertEqual(self.run_cli("gate", cid, "release", "suspend"), 0)
        self.assertEqual(self.run_cli("gate", cid, "release", "approve"), 0)
        self.assertEqual(self.run_cli("move", cid, "done"), 0)
        self.assertEqual(F.load(cid)["outcome"], "aceito")


class TestClosedBashGuardHoles(unittest.TestCase):
    def test_strict_variable_expansion_denied_outside_single_quotes(self):
        for cmd in ("echo $HOME", "cat $ENV_FILE", 'cat "$ENV_FILE"', 'echo "valor $SECRET"',
                    'echo "${HOME}"', "ls $PWD", "cat $1", "echo $@", "echo $?"):
            self.assertEqual(guard(cmd, role="qa", strict=True), 2, cmd)
        # dentro de aspas simples ou '$' final de regex em aspas duplas continuam literais
        for cmd in ("grep -n 'foo$' README.md", "grep -n '$HOME' README.md", 'grep "x$" README.md'):
            self.assertEqual(guard(cmd, role="qa", strict=True), 0, cmd)

    def test_strict_cd_outside_roots_or_into_tmp_or_sensitive_dir_denied(self):
        for cmd in ("cd /etc && ls", "cd /var && ls", "cd ../../../.. && ls",
                    "cd /tmp && ls", "cd /tmp/claude-0 && ls", "cd .git && ls"):
            # .git nao esta em SENSITIVE_READ_RE, mas ls sem -R lista .git; cd /etc, /tmp e sensiveis bloqueiam
            if ".git" not in cmd:
                self.assertEqual(guard(cmd, role="qa", strict=True), 2, cmd)
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            ssh_dir = Path(d) / ".ssh"
            ssh_dir.mkdir()
            rel_ssh = os.path.relpath(ssh_dir, ROOT).replace(os.sep, "/")
            self.assertEqual(guard(f"cd {rel_ssh} && ls", role="qa", strict=True), 2)
        # mesmo se o cwd inicial do payload vier fora das raizes, leitor sem argumento falha
        self.assertEqual(guard("ls", role="qa", strict=True, cwd="/etc"), 2)
        self.assertEqual(guard("grep -r root", role="qa", strict=True, cwd="/etc"), 2)
        self.assertEqual(guard("git status", role="qa", strict=True, cwd="/etc"), 2)

    def test_strict_recursive_readers_cannot_traverse_sensitive_files_or_outside_symlinks(self):
        self.assertEqual(guard("rg --hidden x src", role="qa", strict=True), 2)
        self.assertEqual(guard("rg --no-ignore x src", role="qa", strict=True), 2)
        # na raiz do repo existe .git/config: grep -r e find na raiz sao barrados
        self.assertEqual(guard("grep -r x .", role="qa", strict=True), 2)
        self.assertEqual(guard("grep -r x", role="qa", strict=True), 2)
        self.assertEqual(guard("find . -name '*.py'", role="qa", strict=True), 2)
        self.assertEqual(guard("ls -R .", role="qa", strict=True), 2)

        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            sub = Path(d) / "sub"
            sub.mkdir()
            (sub / "ok.py").write_text("x = 1\n", encoding="utf-8")
            rel = os.path.relpath(d, ROOT).replace(os.sep, "/")
            self.assertEqual(guard(f"grep -rn x {rel}", role="qa", strict=True), 0)
            self.assertEqual(guard(f"rg -n x {rel}", role="qa", strict=True), 0)
            self.assertEqual(guard(f"find {rel} -name '*.py'", role="qa", strict=True), 0)

            # adiciona .env escondido: grep -r, find e ls -R negam
            (sub / ".env").write_text("SECRET=1\n", encoding="utf-8")
            for cmd in (f"grep -rn SECRET {rel}", f"find {rel} -type f", f"ls -R {rel}"):
                self.assertEqual(guard(cmd, role="qa", strict=True), 2, cmd)
            (sub / ".env").unlink()

            # adiciona chave nao-oculta (server.pem): inclusive rg nega
            (sub / "server.pem").write_text("KEY\n", encoding="utf-8")
            for cmd in (f"rg -n KEY {rel}", f"grep -rn KEY {rel}", f"find {rel} -type f"):
                self.assertEqual(guard(cmd, role="qa", strict=True), 2, cmd)

    def test_strict_git_cannot_read_sensitive_files_by_revision_or_path(self):
        for cmd in ("git show HEAD:.env", "git show :.env", "git show :0:.env", "git show main:a/.env.local",
                    "git show HEAD:./.env", "git show HEAD:src/../.env", "git cat-file -p HEAD:.git/config",
                    "git diff HEAD -- .env", "git log -p .env", "git grep -n x .env", "git blame id_rsa",
                    "git show 'HEAD:.en?'", "git log -p '*.pem'", "git diff ':(glob)**/.env'",
                    "git config --list", "git config -l", "git config --get http.extraheader"):
            self.assertEqual(guard(cmd, role="qa", strict=True), 2, cmd)
        for cmd in ("git show HEAD:src/api/orders.py", "git config --get remote.origin.url", "git log --oneline -3"):
            self.assertEqual(guard(cmd, role="qa", strict=True), 0, cmd)

    def test_main_mode_denies_dynamic_push_refspec_and_dynamic_write_targets(self):
        for cmd in ('git push origin "$DESTINO"', 'git push "$REMOTO" feat/x', 'git push origin "HEAD:$ALVO"',
                    'git push origin "$(echo main)"', 'git push origin "`echo main`"',
                    "git push origin MAIN", "git push origin refs/heads/Main",
                    'echo x > "$ARQUIVO"', 'rm -rf "$ALVO"', 'cp README.md "$(echo factory/cards/FF-001.json)"',
                    'sed -i s/a/b/ "$ARQ"', 'tee "$DEST"', 'git checkout "$ALVO"'):
            self.assertEqual(guard(cmd, strict=False), 2, cmd)
        # variavel atribuida literalmente no mesmo comando continua resolvida e aceita quando segura
        for cmd in ('B=factory/FF-010; git push -u origin "$B"',
                    'OUT=/tmp/out.txt; echo ok > "$OUT"',
                    'git stash push -m "nota com $valor literal na mensagem"'):
            self.assertEqual(guard(cmd, strict=False), 0, cmd)
        # e continua barrada quando resolve para alvo proibido
        self.assertEqual(guard('B=main; git push origin "$B"', strict=False), 2)
        self.assertEqual(guard('OUT=factory/cards/FF-001.json; echo x > "$OUT"', strict=False), 2)


if __name__ == "__main__":
    unittest.main()
