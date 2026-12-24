#!/usr/bin/env python3
"""Driver do OpenWiki para a Software Factory (somente biblioteca padrao).

Conduz o ciclo *host-driven* do OpenWiki (`begin -> plano -> paginas -> finish`) por um cliente MCP stdio
SINCRONO, para quando o MCP `openwiki` nao esta conectado a sessao (headless, CI, fallback). O conteudo das
paginas vem de um SPEC (JSON) preparado por quem escreve a documentacao (o agente `docs`); o driver e
deterministico e nao chama nenhum modelo.

O que ele garante (cada item nasceu de um problema observado numa execucao real):
  * uma operacao por vez: o servidor recusa operacoes concorrentes, entao cada requisicao espera a resposta;
  * retoma o run (`openwiki_begin` e idempotente) antes de cada ferramenta: o run ativo vive so na memoria do processo;
  * evidencia de Claim CALCULADA do codigo (def/class/line/lines/range) em vez de numeros de linha digitados;
  * reverte so os efeitos colaterais que o proprio run criou fora de `openwiki/` (CLAUDE.md, AGENTS.md,
    .github/workflows/openwiki-update.yml); nunca descarta trabalho que ja estava no worktree;
  * relatorio no formato de `docs/specs/agent-report.schema.json` (`--card`), pronto para `factory.py ingest`.

Nao toca no estado da Factory (cards/trilha): so produz JSON. Quem registra e o chief-of-staff.

Uso:
  openwiki_driver.py doctor [--root R]
  openwiki_driver.py search --root R "pergunta" [--limit N]
  openwiki_driver.py read   --root R --page P --section S [--section S ...]
  openwiki_driver.py run    --root R --spec SPEC.json [--mode init|update] [--language pt-BR]
                            [--keep-setup] [--dry-run] [--card FF-004]
Spec (JSON):
  {"plan":[{"path","title","purpose","seedPaths","relatedPages"}],
   "pages":{"openwiki/x.md":{"content":"...","replace":[["velho","novo"]],
            "claims":[{"statement","evidence":["factory/f.py::def:nome"]}],
            "revise":[{"match","statement","evidence":[...]}],"retract":["trecho"],"confirm":true}}}
Evidencia: `repo://p#L1-L2` | `p::def:NOME` | `p::class:NOME` | `p::line:TRECHO[:N]` | `p::lines:A-B` | `p::range:TRECHO_A..TRECHO_B`
Codigos de saida: 0 concluido/noop, 1 falhou, 2 OpenWiki indisponivel (NOT_RUN).
"""
import argparse
import ast
import json
import os
import re
import queue
import threading
import shutil
import subprocess
import sys
import time
from pathlib import Path

EXPECTED_TOOLS = {"openwiki_list_workspaces", "openwiki_list_wikis", "openwiki_search", "openwiki_read", "openwiki_begin",
                  "openwiki_submit_plan", "openwiki_next_page", "openwiki_inspect_page_claims", "openwiki_submit_page",
                  "openwiki_finish"}
LIFECYCLE = {"openwiki_submit_plan", "openwiki_next_page", "openwiki_inspect_page_claims", "openwiki_submit_page", "openwiki_finish"}
WIKI_DIR = "openwiki"
# efeitos colaterais conhecidos do `openwiki_begin` (0.9.0): so estes sao revertidos automaticamente
KNOWN_SETUP_FILES = ("CLAUDE.md", "AGENTS.md", ".github/workflows/openwiki-update.yml")
DOCS_CHECK = "openwiki-update"
READ_TIMEOUT = float(os.environ.get("OPENWIKI_DRIVER_TIMEOUT", "300"))


class DriverError(Exception):
    pass


class OpenWikiMissing(DriverError):
    pass


# ----------------------------------------------------------------------- binario / sessao
def find_command():
    """Comando do servidor MCP. OPENWIKI_MCP_CMD (JSON) tem prioridade (testes); depois OPENWIKI_BIN; depois PATH."""
    if os.environ.get("OPENWIKI_MCP_CMD"):
        return json.loads(os.environ["OPENWIKI_MCP_CMD"])
    exe = os.environ.get("OPENWIKI_BIN") or shutil.which("openwiki")
    if not exe:
        raise OpenWikiMissing("CLI `openwiki` nao encontrado (npm install -g openwiki; Node >= 22.22)")
    return [exe, "mcp", "--host", "claude"]


class Session:
    """Cliente MCP stdio sincrono: envia uma requisicao e ESPERA a resposta antes da proxima."""

    def __init__(self, cwd):
        env = {**os.environ, "OPENWIKI_TELEMETRY_DISABLED": "1"}
        self.proc = subprocess.Popen(find_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, cwd=str(cwd), env=env)
        self.n = 0
        # leitura em thread + fila: select() em pipe nao funciona no Windows (so em socket)
        self._lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self.info = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "software-factory-driver", "version": "1"}}).get("result", {})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _pump(self):
        try:
            for line in self.proc.stdout:
                self._lines.put(line)
        except (OSError, ValueError):
            pass
        self._lines.put(None)  # EOF

    def _send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method, params=None):
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        deadline = time.monotonic() + READ_TIMEOUT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise DriverError(f"timeout aguardando resposta do servidor MCP ({READ_TIMEOUT:.0f}s) em {method}")
            try:
                line = self._lines.get(timeout=min(left, 1.0))
            except queue.Empty:
                if self.proc.poll() is not None and self._lines.empty():
                    raise DriverError("servidor MCP encerrou: " + self.proc.stderr.read()[-500:])
                continue
            if line is None:
                raise DriverError("servidor MCP encerrou: " + self.proc.stderr.read()[-500:])
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == self.n:
                return msg

    def tool(self, name, args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})
        if "error" in r:
            return {"_isError": True, "_text": json.dumps(r["error"], ensure_ascii=False)}
        res = r["result"]
        text = "".join(c.get("text", "") for c in res.get("content", []))
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = {"_text": text}
        if not isinstance(body, dict):
            body = {"_value": body}
        if res.get("isError"):
            body["_isError"] = True
        return body

    def tools(self):
        return self.rpc("tools/list")["result"]["tools"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        finally:
            for pipe in (self.proc.stdout, self.proc.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass


# -------------------------------------------------------------------------------- evidencia
def _read(root, rel):
    p = (Path(root) / rel).resolve()
    if Path(root).resolve() not in p.parents and p != Path(root).resolve():
        raise DriverError(f"evidencia fora do repositorio: {rel}")
    if not p.is_file():
        raise DriverError(f"evidencia aponta para arquivo inexistente: {rel}")
    return p.read_text(encoding="utf-8").splitlines()


def resolve_evidence(root, spec):
    """Converte uma forma simbolica em `repo://caminho#La-Lb` calculado do codigo (nunca digitado).
    Aceita tambem o objeto `{"resource": "..."}` (formato da saida do OpenWiki), erro comum de agente."""
    if isinstance(spec, dict) and set(spec) <= {"resource", "version"} and isinstance(spec.get("resource"), str):
        spec = spec["resource"]
    if not isinstance(spec, str):
        raise DriverError(f"evidencia deve ser texto (ou {{\"resource\": texto}}): {spec!r}")
    if spec.startswith("repo://"):
        if not re.fullmatch(r"repo://[^#\s]+(#L\d+-L\d+)?", spec):
            raise DriverError(f"evidencia mal formada: {spec}")
        return spec
    if "::" not in spec:
        raise DriverError(f"evidencia sem forma reconhecida: {spec}")
    rel, how = spec.split("::", 1)
    kind, _, arg = how.partition(":")
    lines = _read(root, rel)
    if kind in ("def", "class"):
        if not rel.endswith(".py"):
            raise DriverError(f"{kind}: so para arquivos .py ({rel})")
        want = (ast.FunctionDef, ast.AsyncFunctionDef) if kind == "def" else (ast.ClassDef,)
        hits = [n for n in ast.walk(ast.parse("\n".join(lines))) if isinstance(n, want) and n.name == arg]
        if not hits:
            raise DriverError(f"{kind} {arg} nao encontrado em {rel}")
        a, b = hits[0].lineno, hits[0].end_lineno
    elif kind == "line":
        needle, _, nth = arg.rpartition(":")
        if not nth.isdigit():
            needle, nth = arg, "1"
        idx = [i for i, l in enumerate(lines, 1) if needle in l]
        n = int(nth)
        if 1 <= n <= len(idx):
            a = b = idx[n - 1]                      # N = N-esima ocorrencia do trecho (forma canonica)
        elif n in idx:
            a = b = n                               # N = numero da linha que contem o trecho (erro comum, sem ambiguidade)
        else:
            raise DriverError(f"trecho nao encontrado em {rel}: {needle!r}"
                              + (f" (ha {len(idx)} ocorrencia(s); N={n} nao e ocorrencia nem linha que o contem)" if idx else ""))
    elif kind == "lines":
        m = re.fullmatch(r"(\d+)-(\d+)", arg)
        if not m or int(m.group(1)) > int(m.group(2)) or int(m.group(2)) > len(lines):
            raise DriverError(f"intervalo invalido para {rel}: {arg} (arquivo tem {len(lines)} linhas)")
        a, b = int(m.group(1)), int(m.group(2))
    elif kind == "range":
        first, _, last = arg.partition("..")
        ia = [i for i, l in enumerate(lines, 1) if first in l]
        if not ia or not last:
            raise DriverError(f"range nao encontrado em {rel}: {arg!r}")
        ib = [i for i, l in enumerate(lines, 1) if last in l and i >= ia[0]]
        if not ib:
            raise DriverError(f"fim do range nao encontrado em {rel}: {last!r}")
        a, b = ia[0], ib[0]
    else:
        raise DriverError(f"forma de evidencia desconhecida: {kind}")
    return f"repo://{rel}#L{a}-L{b}"


def resolve_claims(root, claims):
    out = []
    for c in claims:
        if not c.get("statement") or not c.get("evidence"):
            raise DriverError("todo Claim precisa de statement e ao menos uma evidencia")
        out.append({k: v for k, v in c.items() if k == "id"} | {
            "statement": c["statement"], "evidence": [{"resource": resolve_evidence(root, e)} for e in c["evidence"]]})
    return out


def validate_spec(root, spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("plan"), list) or not spec["plan"]:
        raise DriverError("spec precisa de `plan` (lista nao vazia)")
    pages = spec.get("pages") or {}
    for p in spec["plan"]:
        for k in ("path", "title", "purpose"):
            if not p.get(k):
                raise DriverError(f"item do plano sem `{k}`: {p}")
        if not p["path"].startswith(WIKI_DIR + "/") or ".." in p["path"].split("/"):
            raise DriverError(f"pagina fora de {WIKI_DIR}/: {p['path']}")
        if p["path"] not in pages:
            raise DriverError(f"plano lista {p['path']} mas `pages` nao tem o conteudo/decisoes dela")
    for path, pg in pages.items():
        if not (pg.get("content") or pg.get("replace") or pg.get("revise") or pg.get("retract") or pg.get("confirm")):
            raise DriverError(f"pagina sem nada a fazer: {path}")
        resolve_claims(root, pg.get("claims", []))               # falha cedo: evidencia calculavel?
        for r in pg.get("revise", []):
            resolve_claims(root, [{"statement": r["statement"], "evidence": r["evidence"]}])
    return True


# ------------------------------------------------------------------------------------ git
def git_status(root):
    out = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise DriverError("o diretorio nao e um repositorio git: " + out.stderr.strip()[:200])
    res = {}
    for line in out.stdout.splitlines():
        res[line[3:].strip().strip('"')] = line[:2]
    return res


def revert_side_effects(root, before, keep_setup=False):
    """Reverte so o que o run criou/alterou FORA de openwiki/ e e efeito colateral conhecido; nada mais e tocado."""
    after = git_status(root)
    effects = []
    for path, code in sorted(after.items()):
        if path.startswith(WIKI_DIR + "/"):
            continue
        known = path in KNOWN_SETUP_FILES
        if path in before:  # ja estava sujo antes do run: nao ha como separar o que e do usuario
            effects.append({"path": path, "action": "conflict" if known else "preexisting", "status": code.strip()})
            continue
        if not known:
            effects.append({"path": path, "action": "unexpected", "status": code.strip()})
            continue
        if keep_setup:
            effects.append({"path": path, "action": "kept", "status": code.strip()})
            continue
        # o criterio e o HEAD, nao o indice: efeito em stage tambem precisa sair
        if subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"HEAD:{path}"], capture_output=True).returncode == 0:
            subprocess.run(["git", "-C", str(root), "checkout", "HEAD", "--", path], check=True, capture_output=True)
        else:
            subprocess.run(["git", "-C", str(root), "reset", "-q", "--", path], check=True, capture_output=True)
            Path(root, path).unlink(missing_ok=True)
            for parent in Path(path).parents:  # remove diretorios que ficaram vazios (.github/workflows, .github)
                d = Path(root, parent)
                if str(parent) not in (".", "") and d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
        effects.append({"path": path, "action": "reverted", "status": code.strip()})
    return effects


# ---------------------------------------------------------------------------------- ciclo
def run_lifecycle(root, spec, mode="init", language=None, keep_setup=False, dry_run=False, restart_on_language=True):
    root = str(Path(root).resolve())
    validate_spec(root, spec)
    if not dry_run:
        find_command()  # falha cedo e com clareza (OpenWikiMissing -> NOT_RUN) antes de tocar no git ou no disco
    report = {"status": "dry-run" if dry_run else "failed", "mode": mode, "language": language, "root": root,
              "pages": [], "claims": 0, "side_effects": [], "files_changed": [], "notes": []}
    if dry_run:
        report["pages"] = [{"path": p["path"], "status": "validada"} for p in spec["plan"]]
        return report
    before = git_status(root)
    s = Session(root)
    try:
        args = {"root": root, "mode": mode} | ({"language": language} if language else {})
        b = s.tool("openwiki_begin", args)
        if b.get("_isError") and "wiki language" in b.get("_text", "") and restart_on_language:
            # o idioma de um run interrompido e fixo: se nada foi concluido, descarta o estado transiente e recomeca
            run_json = Path(root, WIKI_DIR, ".run.json")
            state = json.loads(run_json.read_text(encoding="utf-8")) if run_json.exists() else {}
            if state.get("phase") != "planning":
                raise DriverError("run interrompido em outro idioma ja tem paginas concluidas: retome sem --language ou descarte o run")
            run_json.unlink()
            report["notes"].append("idioma do run fixo: estado transiente (.run.json) descartado antes de qualquer pagina")
            b = s.tool("openwiki_begin", args)
        if b.get("_isError"):
            raise DriverError(f"openwiki_begin: {b.get('_text')}")
        report["language"] = b.get("language", language)
        if b.get("status") == "noop":
            report["status"] = "noop"
            return report
        rid = b["runId"]
        report["runId"] = rid
        pages = spec.get("pages", {})
        # Falha cedo e com a lista COMPLETA: toda pagina com Claim pedindo atencao precisa de decisao no spec.
        issue_pages = sorted({str(x).lstrip("/") for x in (b.get("claimIssuePages") or [])})
        missing = [x for x in issue_pages if x not in pages]
        if missing:
            raise DriverError(f"o update tem {len(missing)} pagina(s) com Claims pedindo atencao que o spec nao cobre: {missing}. "
                              "Adicione cada uma em `pages` (confirm/revise/retract) e rode de novo; o run permanece retomavel")
        if b.get("phase") == "planning":
            plan = {"runId": rid, "pages": [{k: v for k, v in p.items() if k in ("path", "title", "purpose", "seedPaths", "relatedPages", "instructions")}
                                            for p in spec["plan"]]}
            r = s.tool("openwiki_submit_plan", plan)
            if r.get("_isError"):
                raise DriverError(f"openwiki_submit_plan: {r.get('_text')}")
        while True:
            n = s.tool("openwiki_next_page", {"runId": rid})
            if n.get("_isError"):
                raise DriverError(f"openwiki_next_page: {n.get('_text')}")
            if n.get("status") != "pending":
                break
            job = n["job"]
            rel = job["path"].lstrip("/")
            if rel not in pages:
                att = [c.get("statement", "")[:60] for c in job.get("claimsRequiringAttention", [])]
                raise DriverError(f"a fila do OpenWiki tem {rel}, que o spec nao cobre (o update enfileira toda pagina afetada pela mudanca; "
                                  f"o run permanece retomavel). Adicione pages[{rel!r}] (ex.: {{\"confirm\": true}} para reconfirmar, ou revise/retract)"
                                  + (f"; Claims pedindo atencao: {att}" if att else ""))
            pg = pages[rel]
            target = Path(root, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            if pg.get("content"):
                target.write_text(pg["content"], encoding="utf-8")
            if pg.get("replace"):
                text = target.read_text(encoding="utf-8")
                for old, new in pg["replace"]:
                    if text.count(old) != 1:
                        raise DriverError(f"trecho a substituir nao e unico em {rel}: {old[:60]!r}")
                    text = text.replace(old, new)
                target.write_text(text, encoding="utf-8")
            payload = {"runId": rid, "jobId": job["id"]}
            claims = resolve_claims(root, pg.get("claims", []))
            existing = []
            if pg.get("revise") or pg.get("retract"):
                ins = s.tool("openwiki_inspect_page_claims", {"runId": rid, "jobId": job["id"]})
                existing = ins.get("claims", [])
            for rv in pg.get("revise", []):
                hit = [c for c in existing if rv["match"] in c["statement"]]
                if len(hit) != 1:
                    raise DriverError(f"claim a revisar nao e unico em {rel}: {rv['match']!r} ({len(hit)} achados)")
                claims.append({"id": hit[0]["id"], "statement": rv["statement"],
                               "evidence": [{"resource": resolve_evidence(root, e)} for e in rv["evidence"]]})
            if claims:
                payload["claims"] = claims
            if pg.get("retract"):
                ids = []
                for m in pg["retract"]:
                    hit = [c for c in existing if m in c["statement"]]
                    if len(hit) != 1:
                        raise DriverError(f"claim a retratar nao e unico em {rel}: {m!r}")
                    ids.append(hit[0]["id"])
                payload["retractedClaimIds"] = ids
            if pg.get("confirm"):  # reconfirma os Claims que pedem atencao, menos os que esta pagina revisa ou retrata
                decided = {c["id"] for c in claims if "id" in c} | set(payload.get("retractedClaimIds", []))
                payload["confirmedClaimIds"] = [c["id"] for c in job.get("claimsRequiringAttention", []) if "id" in c and c["id"] not in decided]
            r = s.tool("openwiki_submit_page", payload)
            if r.get("_isError"):
                raise DriverError(f"openwiki_submit_page({rel}): {r.get('_text')}")
            report["pages"].append({"path": rel, "status": r.get("status"), "claims_submitted": len(claims)})
            report["claims"] += len(claims)
        f = s.tool("openwiki_finish", {"runId": rid})
        if f.get("_isError") or f.get("status") != "complete":
            raise DriverError(f"openwiki_finish: {f.get('_text') or f}")
        report["status"] = "complete"
    except OpenWikiMissing:
        raise
    except DriverError as e:
        report["notes"].append(str(e))
        report["status"] = "failed"
    finally:
        s.close()
        Path(root, WIKI_DIR, ".run.json").unlink(missing_ok=True) if report["status"] == "complete" else None
        report["side_effects"] = revert_side_effects(root, before, keep_setup)
        after = git_status(root)
        report["files_changed"] = sorted(p for p in after if p.startswith(WIKI_DIR + "/") and after[p] != before.get(p))
    return report


def docs_report(report, card):
    """Relatorio no formato de agent-report.schema.json, pronto para `factory.py ingest <card> --file -`."""
    status = {"complete": "PASS", "noop": "PASS", "failed": "FAIL", "not_run": "NOT_RUN"}.get(report["status"], "NOT_RUN")
    ref = f"openwiki_finish: {report['status']} (run {report.get('runId', '-')}, {len(report['pages'])} paginas, {report['claims']} claims)"
    check = {"check": DOCS_CHECK, "status": status, "kind": "read", "note": "; ".join(report["notes"])[:400]}
    if status == "PASS":
        check["ref"] = ref
    findings = []
    for e in report["side_effects"]:
        if e["action"] in ("reverted", "kept", "conflict", "unexpected", "preexisting"):
            sev = "high" if e["path"] in KNOWN_SETUP_FILES else "medium"
            findings.append({"severity": sev, "where": e["path"], "text": f"efeito colateral do OpenWiki fora de {WIKI_DIR}/ ({e['action']})"})
    return {"role": "docs", "card": card,
            "summary": f"Ciclo OpenWiki ({report['mode']}, {report.get('language')}): {report['status']}; {len(report['pages'])} paginas, {report['claims']} claims.",
            "checks": [check], "findings": findings,
            "files_changed": [p for p in report["files_changed"] if p.startswith(WIKI_DIR + "/")],
            "not_verified": ["conteudo semantico alem da ligacao Claim->linhas (exige revisao independente)",
                             "execucao de testes (sem CI)"]}


# --------------------------------------------------------------------------------------- CLI
def cmd_doctor(a):
    out = {"openwiki": None, "node": shutil.which("node"), "tools_ok": False, "missing_tools": sorted(EXPECTED_TOOLS)}
    try:
        cmd = find_command()
        out["openwiki"] = cmd[0]
        s = Session(Path(a.root).resolve())
        try:
            names = {t["name"] for t in s.tools()}
            out.update(server=s.info.get("serverInfo"), tools_ok=EXPECTED_TOOLS <= names, missing_tools=sorted(EXPECTED_TOOLS - names))
        finally:
            s.close()
    except OpenWikiMissing as e:
        out["error"] = str(e)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 2
    except DriverError as e:
        out["error"] = str(e)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["tools_ok"] else 1


def with_session(root, fn):
    s = Session(Path(root).resolve())
    try:
        return fn(s)
    finally:
        s.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="openwiki_driver")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("doctor"); d.add_argument("--root", default=".")
    se = sub.add_parser("search"); se.add_argument("--root", default="."); se.add_argument("query"); se.add_argument("--limit", type=int, default=5)
    rd = sub.add_parser("read"); rd.add_argument("--root", default="."); rd.add_argument("--page", required=True)
    rd.add_argument("--section", action="append", required=True); rd.add_argument("--provenance", action="store_true")
    ru = sub.add_parser("run"); ru.add_argument("--root", default="."); ru.add_argument("--spec", required=True)
    ru.add_argument("--mode", choices=["init", "update"], default="init"); ru.add_argument("--language")
    ru.add_argument("--keep-setup", action="store_true"); ru.add_argument("--dry-run", action="store_true"); ru.add_argument("--card")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "doctor":
            return cmd_doctor(a)
        root = str(Path(a.root).resolve())
        if a.cmd == "search":
            print(json.dumps(with_session(root, lambda s: s.tool("openwiki_search", {"root": root, "query": a.query, "limit": a.limit})), ensure_ascii=False, indent=1))
            return 0
        if a.cmd == "read":
            args = {"root": root, "page": a.page, "sections": a.section, "includeProvenance": a.provenance}
            print(json.dumps(with_session(root, lambda s: s.tool("openwiki_read", args)), ensure_ascii=False, indent=1))
            return 0
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        try:
            rep = run_lifecycle(root, spec, a.mode, a.language, a.keep_setup, a.dry_run)
        except OpenWikiMissing as e:
            rep = {"status": "not_run", "mode": a.mode, "language": a.language, "pages": [], "claims": 0, "side_effects": [],
                   "files_changed": [], "notes": [str(e)]}
        out = docs_report(rep, a.card) if a.card else rep
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return {"complete": 0, "noop": 0, "dry-run": 0, "not_run": 2}.get(rep["status"], 1)
    except DriverError as e:
        print(json.dumps({"status": "failed", "error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 2 if isinstance(e, OpenWikiMissing) else 1


if __name__ == "__main__":
    sys.exit(main())
