#!/usr/bin/env python3
"""Servidor MCP (stdio, JSON-RPC 2.0, so biblioteca padrao) da Software Factory.

Da aos agentes ferramentas TIPADAS em vez de strings de shell. Escrita limitada a `ingest`
(relatorio estruturado). De proposito NAO expoe: abrir card, aprovar/recusar gate, mover coluna,
entrega ou merge. Isso continua so com o chief-of-staff (CLI) e com o humano (regra `ask`).
"""
import json
import sys

import factory as F

PROTOCOL = "2025-06-18"
OBJ = {"type": "object"}

TOOLS = {
    "factory_board": ("Quadro: cards por coluna, com gates e tentativas.", {"type": "object", "properties": {}}),
    "factory_card": ("Card completo (criterios, fatias, gates, evidencia, entrega).",
                     {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}),
    "factory_trail": ("Ultimas linhas da trilha de auditoria (opcionalmente de um card).",
                      {"type": "object", "properties": {"card": {"type": "string"}, "limit": {"type": "integer"}}}),
    "factory_wave": ("Proxima onda: ate 5 cards prontos, aprovados e sem caminhos em comum.",
                     {"type": "object", "properties": {}}),
    "factory_scope_check": ("Confere se caminhos estao dentro das fatias do card (e fora de factory/, .claude/, .git/).",
                            {"type": "object", "properties": {"id": {"type": "string"},
                             "paths": {"type": "array", "items": {"type": "string"}}}, "required": ["id", "paths"]}),
    "factory_ingest_report": ("Registra o relatorio estruturado de um agente (docs/specs/agent-report.schema.json): "
                              "evidencias tipadas, achados e arquivos do builder, com checagem de escopo. "
                              "Opcional `diff` (texto unificado): pr-review precisa cobrir o diff e citar so linhas dos hunks.",
                              {"type": "object", "properties": {"id": {"type": "string"}, "report": OBJ,
                                                                "diff": {"type": "string"}},
                               "required": ["id", "report"]}),
    "factory_verify_trail": ("Verifica a cadeia de hashes da trilha (detecta linha alterada/removida).",
                             {"type": "object", "properties": {}}),
    "factory_stats": ("Cards por coluna, despachos de subagentes, paralelismo de pico e duracao media.",
                      {"type": "object", "properties": {}}),
}


MAX_LINE = 1_000_000  # 1 MB por mensagem


def need_args(args, **types):
    if not isinstance(args, dict):
        raise F.FactoryError("arguments deve ser um objeto")
    for k, t in types.items():
        if not isinstance(args.get(k), t):
            raise F.FactoryError(f"argumento '{k}' ausente ou com tipo errado")


def call(name, args):
    if not isinstance(args, dict):
        raise F.FactoryError("arguments deve ser um objeto")
    if name == "factory_board":
        return F.board_data()
    if name == "factory_card":
        need_args(args, id=str)
        return F.load(args["id"])
    if name == "factory_trail":
        need_args(args)
        rows = []
        for l in F._trail_lines():
            try:
                rows.append(json.loads(l))
            except json.JSONDecodeError:
                rows.append({"card": "?", "event": "LINHA ILEGIVEL", "detail": l[:80]})
        if args.get("card") is not None:
            rows = [r for r in rows if r.get("card") == args["card"]]
        limit = args.get("limit", 30)
        limit = limit if isinstance(limit, int) and not isinstance(limit, bool) else 30
        return rows[-max(1, min(limit, 200)):]
    if name == "factory_wave":
        return F.compute_wave()
    if name == "factory_scope_check":
        need_args(args, id=str, paths=list)
        if not all(isinstance(p, str) for p in args["paths"]):
            raise F.FactoryError("paths deve ser lista de texto")
        bad = F.scope_violations(F.load(args["id"]), args["paths"])
        return {"ok": not bad, "violations": bad}
    if name == "factory_ingest_report":
        need_args(args, id=str, report=dict)
        if args.get("diff") is not None and not isinstance(args["diff"], str):
            raise F.FactoryError("argumento 'diff' deve ser texto")
        with F.locked():
            return F.ingest(args["id"], args["report"], diff=args.get("diff"))
    if name == "factory_verify_trail":
        return F.verify_trail()  # sem --anchor/--strict aqui: o ancora fica fora do alcance dos agentes
    if name == "factory_stats":
        return {"dispatch": F.dispatch_stats(), "trail": F.verify_trail(), "board": {k: len(v) for k, v in F.board_data().items()}}
    raise F.FactoryError(f"ferramenta desconhecida: {name}")


def err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle(msg):
    if not isinstance(msg, dict):
        return err(None, -32600, "requisicao invalida: esperado objeto JSON")
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notificacao (ex.: notifications/initialized): sem resposta
        return None
    if method == "initialize":
        result = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "factory", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s) in TOOLS.items()]}
    elif method == "tools/call":
        p = msg.get("params")
        try:
            if not isinstance(p, dict):
                raise F.FactoryError("params deve ser um objeto")
            out = call(p.get("name"), p.get("arguments") if p.get("arguments") is not None else {})
            result = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]}
        except Exception as e:  # o servidor nunca cai por causa de uma chamada
            result = {"content": [{"type": "text", "text": f"ERRO: {type(e).__name__}: {e}"}], "isError": True}
    else:
        return err(mid, -32601, f"metodo desconhecido: {method}")
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    while True:
        line = sys.stdin.readline(MAX_LINE + 1)
        if not line:
            break
        if len(line) > MAX_LINE and not line.endswith("\n"):
            while True:  # descarta o resto da linha gigante
                rest = sys.stdin.readline(MAX_LINE)
                if not rest or rest.endswith("\n"):
                    break
            resp = err(None, -32600, "mensagem grande demais")
        elif not line.strip():
            continue
        else:
            try:
                resp = handle(json.loads(line))
            except json.JSONDecodeError:
                resp = err(None, -32700, "JSON invalido")
            except Exception as e:
                resp = err(None, -32603, f"erro interno: {type(e).__name__}")
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
