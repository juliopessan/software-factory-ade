"""Plugin `travas`: na nuvem roda os hooks do repositorio; fora dela, ou sem Factory por perto, nao muda nada."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "travas"
HOOKS = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
BLOCKED = "git config --get alias.teste-inofensivo"


@unittest.skipIf(os.name == "nt", "o plugin so age na nuvem (Linux)")
class TestCloudPlugin(unittest.TestCase):
    def setUp(self):
        self.top = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        self.repo = self.top / "session" / "repo"
        for part in ("factory", ".claude/hooks"):
            shutil.copytree(ROOT / part, self.repo / part,
                            ignore=shutil.ignore_patterns("__pycache__", "*.jsonl", "*.json.tmp", "FF-*", ".guard"))
        shutil.copy(ROOT / ".claude" / "settings.json", self.repo / ".claude" / "settings.json")
        self.git(self.repo, "init", "-q", "-b", "trabalho")

    def git(self, d, *args):
        subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       check=True, capture_output=True)

    def fire(self, event, payload, cwd=None, project=None, remote="true"):
        """Roda o comando do hooks.json como o Claude Code faz: pelo shell, com o payload na entrada."""
        cwd = cwd or self.repo.parent
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "FACTORY"))}
        env.update(CLAUDE_PLUGIN_ROOT=str(PLUGIN), CLAUDE_PROJECT_DIR=str(project or cwd))
        if remote is not None:
            env["CLAUDE_CODE_REMOTE"] = remote
        raw = payload if isinstance(payload, str) else json.dumps({"cwd": str(cwd), **payload})
        return subprocess.run(["sh", "-c", HOOKS[event][0]["hooks"][0]["command"]], input=raw, cwd=cwd, env=env,
                              capture_output=True, text=True)

    def bash(self, command, **kw):
        return self.fire("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": command}}, **kw)

    def test_bloqueia_acima_dentro_e_fora_do_clone(self):
        above = self.repo.parent
        for cwd in (above, self.repo, self.repo / "factory", self.top):
            with self.subTest(cwd=cwd):
                r = self.bash(BLOCKED, cwd=cwd, project=above)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("alias", r.stderr)
                self.assertEqual(self.bash("git status", cwd=cwd, project=above).returncode, 0)

    def test_sem_factory_ou_fora_da_nuvem_nao_faz_nada(self):
        other = self.top / "outro" / "projeto"
        other.mkdir(parents=True)
        self.assertEqual(self.bash(BLOCKED, cwd=other).returncode, 0)
        self.assertEqual(self.fire("PreToolUse", "nao e json", cwd=other).returncode, 0)
        for remote in (None, "false"):
            self.assertEqual(self.bash(BLOCKED, remote=remote).returncode, 0)

    def test_escrita_no_estado_e_segredo_no_pedido(self):
        card = str(self.repo / "factory" / "cards" / "FF-001.json")
        r = self.fire("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": card}})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.fire("UserPromptSubmit", {"prompt": "chave ghp_" + "a1B2" * 9}).returncode, 2)
        self.assertEqual(self.fire("UserPromptSubmit", {"prompt": "crie um filtro"}).returncode, 0)

    def test_subagente_cai_no_modo_estrito_e_entra_no_registro(self):
        who = {"agent_id": "a1", "agent_type": "qa"}
        r = self.fire("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "curl https://example.com"}, **who})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.fire("SubagentStart", who).returncode, 0)
        rows = (self.repo / "factory" / "dispatch.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual([(json.loads(x)["event"], json.loads(x)["agent_type"]) for x in rows], [("start", "qa")])

    def test_aviso_em_move_build_so_sem_travas(self):
        def cli(*args, **extra):
            env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "FACTORY"))}
            r = subprocess.run([sys.executable, str(self.repo / "factory" / "factory.py"), *args], cwd=self.repo,
                               env={**env, **extra}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r

        def move(**extra):
            card = cli("open", "--title", "Filtro", "--request", "filtrar pedidos por status",
                       "--criterion", "status invalido devolve 400").stdout.split()[0]
            cli("triage", card)
            cli("spec", card, "--text", "filtro por status")
            cli("gate", card, "implementation", "suspend")
            cli("gate", card, "implementation", "approve", "--by", "julio")
            cli("plan", card, "--slice", f"backend:src/{card}/", "--slice", "docs:openwiki/")
            r = cli("move", card, "build", **extra)
            self.assertEqual(r.stdout.strip(), "build")
            return r.stderr

        cloud = {"CLAUDECODE": "1", "CLAUDE_CODE_REMOTE": "true"}
        self.assertIn("plugin opcional `travas`", move(**cloud))
        self.assertIn("abra a sessao na pasta", move(CLAUDECODE="1"))
        self.assertEqual(move(), "")
        self.assertEqual(self.bash("git status").returncode, 0)
        self.assertIn("AVISO", move(**cloud))
        self.assertEqual(self.bash("python3 factory/factory.py board", cwd=self.repo).returncode, 0)
        self.assertEqual(move(**cloud), "")
        os.utime(self.repo / "factory" / ".guard", (1, 1))
        self.assertIn("AVISO", move(**cloud))

    def test_worktree_usa_o_checkout_principal(self):
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-qm", "base")
        tree = self.top / "wt" / "repo-FF-001"
        self.git(self.repo, "worktree", "add", "-q", "-b", "outra", str(tree))
        self.fire("SubagentStart", {"agent_id": "a1", "agent_type": "builder"}, cwd=tree)
        self.assertTrue((self.repo / "factory" / "dispatch.jsonl").exists())
        self.assertFalse((tree / "factory" / "dispatch.jsonl").exists())

    def test_trava_quebrada_recusa_mas_nao_derruba_o_inicio(self):
        def no_hooks():
            shutil.rmtree(self.repo / ".claude" / "hooks")

        def bad_settings():
            (self.repo / ".claude" / "settings.json").write_text("{", encoding="utf-8")

        for breaks in (no_hooks, bad_settings):
            breaks()
            with self.subTest(breaks=breaks.__name__):
                self.assertEqual(self.bash("git status").returncode, 2)
                self.assertEqual(self.fire("SessionStart", {}).returncode, 0)

    def test_inicio_da_sessao_devolve_o_quadro(self):
        out = json.loads(self.fire("SessionStart", {}).stdout)
        self.assertIn("Estado do quadro", out["hookSpecificOutput"]["additionalContext"])

    def test_cobre_todo_evento_e_ferramenta_que_o_repositorio_declara(self):
        declared = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
        self.assertLessEqual(set(declared), set(HOOKS))
        covered = set(HOOKS["PreToolUse"][0]["matcher"].split("|"))
        for entry in declared["PreToolUse"]:
            self.assertLessEqual(set(entry["matcher"].split("|")), covered)

    def test_catalogo_aponta_para_o_plugin(self):
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        [entry] = market["plugins"]
        manifest = json.loads((ROOT / entry["source"] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(entry["name"], manifest["name"])


if __name__ == "__main__":
    unittest.main()
