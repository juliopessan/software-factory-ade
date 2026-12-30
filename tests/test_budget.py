"""Orcamento por card: cada agente acionado conta, no limite nada novo comeca, e so uma pessoa libera mais."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402
from test_factory_gates import Cycle, RUN  # noqa: E402

SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
NOT_RUN = {"check": "leitura", "status": "NOT_RUN"}


class Budget(Cycle):
    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = F.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def spend(self, cid, n, role="builder"):
        for _ in range(n):
            F.count_dispatch(role, f"card {cid}")

    def used(self, cid):
        return F.budget_view(F.load(cid))["used"]

    def verified(self):
        """Card em qa com QA e Security registrados."""
        cid = self.in_qa()
        self.report(cid, "qa", {"check": "product-tests", "status": "PASS", "kind": "ci", "ref": RUN})
        self.report(cid, "security", {"check": "segredos", "status": "PASS", "kind": "read", "ref": "c1"})
        return cid


class TestLimit(Budget):
    def test_o_limite_e_gravado_na_abertura(self):
        first = self.ready_approved()
        (F.ROOT / "config.json").write_text(json.dumps({"max_agents_per_card": 3}), encoding="utf-8")
        second = self.ready_approved()
        self.assertEqual([F.budget_view(F.load(c))["limit"] for c in (first, second)], [12, 3])

    def test_limite_invalido_na_configuracao_recusa_abrir(self):
        for bad in (0, -1, "12", True, None):
            (F.ROOT / "config.json").write_text(json.dumps({"max_agents_per_card": bad}), encoding="utf-8")
            rc, _, err = self.cli("open", "--title", "t", "--request", "r", "--criterion", "c")
            self.assertEqual(rc, 1, bad)
            self.assertIn("max_agents_per_card", err)

    def test_no_limite_recusa_e_mostra_como_liberar(self):
        cid = self.ready_approved()
        self.spend(cid, 12)
        with self.assertRaisesRegex(F.FactoryError, rf"12 de 12.*budget {cid} --add 4 --by"):
            self.spend(cid, 1)
        self.assertEqual(self.used(cid), 12)

    def test_no_limite_nenhuma_etapa_que_pede_agente_comeca(self):
        ready = self.ready_approved()
        self.spend(ready, 12)
        build = self.ready_approved(("backend:src/b/",))
        self.run_cli("move", build, "build")
        self.spend(build, 12)
        qa = self.in_qa(("backend:src/c/",))
        self.spend(qa, 12)
        for args in (("move", ready, "build"), ("move", build, "qa"), ("replan", build, "--reason", "x"),
                     ("rework", qa, "--reason", "x")):
            before = F.load(args[1])
            rc, _, err = self.cli(*args)
            self.assertEqual(rc, 1, args)
            self.assertIn("orcamento", err)
            self.assertEqual(F.load(args[1]), before)
        self.assertNotIn(ready, [c["id"] for c in F.compute_wave()])

    def test_card_verificado_chega_a_done_no_limite(self):
        cid = self.verified()
        self.spend(cid, 12 - self.used(cid))
        fake_github.install(self, by="joana")
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        self.approve_merge(cid)
        self.run_cli("gate", cid, "release", "suspend")
        self.assertEqual(self.run_cli("gate", cid, "release", "approve"), 0)
        self.assertEqual(self.run_cli("move", cid, "done"), 0)


class TestReports(Budget):
    def test_relatorio_do_agente_ja_contado_entra_sem_somar(self):
        cid = self.in_qa()
        self.spend(cid, 11)
        self.spend(cid, 1, "security")
        self.report(cid, "security", NOT_RUN)
        self.assertEqual(F.budget_view(F.load(cid)), {"limit": 12, "used": 12, "inferred": 0})

    def test_sem_hooks_cada_relatorio_conta_como_inferido(self):
        cid = self.in_qa()
        for role in ("architect", "qa", "security", "client-agent", "pr-review", "qa"):
            self.report(cid, role, NOT_RUN)
        self.assertEqual(F.budget_view(F.load(cid)), {"limit": 12, "used": 6, "inferred": 6})

    def test_card_anterior_a_regra_nao_e_medido_nem_travado(self):
        cid = self.in_qa()
        card = F.load(cid)
        del card["budget"]
        F.save(card)
        self.spend(cid, 13)
        self.report(cid, "qa", NOT_RUN)
        self.assertIsNone(F.budget_view(F.load(cid)))
        self.assertEqual(self.run_cli("rework", cid, "--reason", "x"), 0)
        rc, _, err = self.cli("budget", cid, "--add", "4", "--by", "joana", "--reason", "x")
        self.assertEqual(rc, 1)
        self.assertIn("anterior", err)


class TestRelease(Budget):
    def test_liberar_soma_ao_limite_e_nao_mexe_no_resto(self):
        cid = self.verified()
        self.spend(cid, 12 - self.used(cid))
        before = F.load(cid)
        self.assertEqual(self.run_cli("budget", cid, "--add", "4", "--by", "joana", "--reason", "pode seguir"), 0)
        after = F.load(cid)
        self.assertEqual(F.budget_view(after), {"limit": 16, "used": 12, "inferred": 2})
        self.assertEqual({k: v for k, v in after.items() if k != "budget"},
                         {k: v for k, v in before.items() if k != "budget"})
        last = json.loads(F._trail_lines()[-1])
        self.assertEqual((last["event"], last["actor"]), ("budget_added", "joana"))
        self.assertIn("pode seguir", last["detail"])
        self.spend(cid, 1)

    def test_liberar_exige_pessoa_motivo_e_numero_positivo(self):
        cid = self.ready_approved()
        for by, reason, add in (("chief-of-staff", "x", "4"), ("", "x", "4"), ("joana", " ", "4"),
                                ("joana", "x", "0"), ("joana", "x", "-2")):
            self.assertEqual(self.run_cli("budget", cid, "--add", add, "--by", by, "--reason", reason), 1)
        self.assertEqual(self.run_cli("--actor", "builder", "budget", cid, "--add", "4", "--by", "joana",
                                      "--reason", "x"), 1)
        self.assertEqual(F.budget_view(F.load(cid))["limit"], 12)

    def test_claude_code_pede_confirmacao_para_liberar(self):
        self.assertIn("Bash(python3 factory/factory.py budget *)", SETTINGS["permissions"]["ask"])


class TestDispatchHook(Budget):
    def fire(self, tool_input, tool_use_id=None, raw=None, home=None):
        """Roda o comando declarado no settings.json, pelo shell, como o Claude Code."""
        [entry] = [e for e in SETTINGS["hooks"]["PreToolUse"] if "Agent" in e["matcher"].split("|")]
        env = {**os.environ, "FACTORY_HOME": str(home or F.ROOT), "CLAUDE_PROJECT_DIR": str(ROOT)}
        body = {"tool_name": "Agent", "tool_input": tool_input, "tool_use_id": tool_use_id}
        return subprocess.run(["sh", "-c", entry["hooks"][0]["command"]], env=env, capture_output=True, text=True,
                              input=raw if raw is not None else json.dumps(body))

    def agent(self, prompt, role="builder", **kw):
        return self.fire({"subagent_type": role, "prompt": prompt, "description": "tarefa"}, **kw)

    def test_dois_acionamentos_simultaneos_so_um_passa(self):
        cid = self.ready_approved()
        self.spend(cid, 11)
        with ThreadPoolExecutor(2) as pool:
            done = list(pool.map(lambda i: self.agent(f"construa {cid}", tool_use_id=f"t{i}"), range(2)))
        self.assertEqual(sorted(r.returncode for r in done), [0, 2])
        self.assertEqual(self.used(cid), 12)

    def test_papel_da_factory_exige_exatamente_um_card_existente(self):
        one, two = self.ready_approved(), self.ready_approved(("backend:src/b/",))
        for prompt in ("construa", f"{one} e {two}", "FF-999"):
            r = self.agent(prompt)
            self.assertEqual(r.returncode, 2, prompt)
            self.assertIn("card", r.stderr)
        self.assertEqual(self.agent(f"{one} no worktree ../wt/repo-{one}").returncode, 0)
        self.assertEqual((self.used(one), self.used(two)), (1, 0))

    def test_outro_agente_so_conta_quando_cita_um_card(self):
        cid = self.ready_approved()
        self.assertEqual(self.agent("procure um arquivo", role="Explore").returncode, 0)
        self.assertEqual(self.used(cid), 0)
        self.assertEqual(self.agent(f"procure algo do {cid}", role="Explore").returncode, 0)
        self.assertEqual(self.used(cid), 1)

    def test_o_mesmo_acionamento_visto_por_dois_hooks_conta_uma_vez(self):
        cid = self.ready_approved()
        for _ in range(2):
            self.assertEqual(self.agent(cid, tool_use_id="t1").returncode, 0)
        self.assertEqual(self.used(cid), 1)
        self.agent(cid, tool_use_id="t2")  # nova tentativa e outro acionamento
        self.assertEqual(self.used(cid), 2)

    def test_falha_ao_contar_recusa_o_acionamento(self):
        cid = self.ready_approved()
        self.assertEqual(self.fire({}, raw="nao e json").returncode, 2)
        self.assertEqual(self.fire("texto").returncode, 2)
        home = F.ROOT.parent / (F.ROOT.name + "-ruim")
        shutil.copytree(F.ROOT, home)
        self.addCleanup(shutil.rmtree, home, True)
        (home / "trail.jsonl").write_text("lixo\n", encoding="utf-8")
        self.assertEqual(self.agent(cid, home=home).returncode, 2)


class TestObserved(Budget):
    def stop(self, agent, prompt, usages):
        """Transcript no formato do Claude Code: uma linha por bloco, com a mesma `usage` repetida."""
        path = F.ROOT / f"{agent}.jsonl"
        rows = [{"type": "user", "message": {"role": "user", "content": prompt}}]
        for n, (new, read, write) in enumerate(usages):
            row = {"type": "assistant", "message": {"id": f"m{n}", "usage": {
                "input_tokens": new, "cache_read_input_tokens": read, "cache_creation_input_tokens": write,
                "output_tokens": 1}}}
            rows += [row, row]
        path.write_text("\n".join(map(json.dumps, rows)) + "\nlinha cortad", encoding="utf-8")
        self.log("stop", agent, agent_transcript_path=str(path))

    def log(self, event, agent, role="builder", **payload):
        env = {**os.environ, "FACTORY_HOME": str(F.ROOT), "CLAUDE_PROJECT_DIR": str(ROOT)}
        subprocess.run([sys.executable, str(ROOT / ".claude/hooks/dispatch_log.py"), event], env=env, check=True,
                       input=json.dumps({"agent_id": agent, "agent_type": role, **payload}), text=True)

    def report_text(self, cid):
        self.assertEqual(self.run_cli("report", cid), 0)
        text = (F.REPORTS / f"{cid}.md").read_text(encoding="utf-8")
        return text.split("## Orcamento")[1].split("##")[0]

    def test_mensagem_repetida_nao_soma_e_o_ultimo_registro_do_agente_vale(self):
        cid = self.ready_approved()
        self.stop("a1", f"construa {cid}", [(10, 100, 5)])
        for _ in range(2):  # hooks em dobro
            self.stop("a1", f"construa {cid}", [(10, 100, 5), (1, 200, 7)])
        self.stop("a2", "outro assunto", [(999, 999, 999)])
        self.assertEqual(F.observed(cid)["tokens"], {"input": 11, "cache_read": 300, "cache_write": 12})

    def test_sem_transcript_e_nao_medido(self):
        cid = self.ready_approved()
        self.spend(cid, 1)
        self.log("start", "a1")
        self.log("stop", "a1")
        self.assertIsNone(F.observed(cid)["tokens"])
        self.assertIn("Tokens: nao medido", self.report_text(cid))

    def test_relatorio_final_mostra_o_gasto(self):
        cid = self.in_qa()
        self.spend(cid, 2)
        self.report(cid, "qa", NOT_RUN)
        self.run_cli("rework", cid, "--reason", "falhou")
        self.stop("a1", f"construa {cid}", [(10, 100, 5)])
        text = self.report_text(cid)
        for part in ("3 de 12 (1 inferido", "builder: 2", "qa: 1", "Rodadas de correcao: 1", "entrada 10",
                     "leitura de cache 100", "escrita de cache 5", "saida nao medida", "orquestrador"):
            self.assertIn(part, text)

    def test_relatorio_de_card_antigo_diz_nao_medido(self):
        cid = self.ready_approved()
        card = F.load(cid)
        del card["budget"]
        F.save(card)
        self.assertIn("Agentes: nao medido", self.report_text(cid))

    def test_hook_em_dobro_nao_dobra_a_telemetria(self):
        for event in ("start", "start", "stop", "stop"):
            self.log(event, "a1")
        stats = F.dispatch_stats()
        self.assertEqual((stats["dispatches"], stats["peak_parallel"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
