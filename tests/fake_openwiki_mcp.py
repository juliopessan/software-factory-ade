#!/usr/bin/env python3
"""Servidor MCP FALSO que imita o contrato observado do `openwiki mcp --host claude` (0.9.0), para testar o driver
sem Node nem OpenWiki. Imita de proposito os comportamentos que importam:
  * o run ativo vive so na memoria do processo: ferramentas do ciclo sem `openwiki_begin` antes dao `invalid_state`;
  * `begin` e idempotente (retoma o run de openwiki/.run.json) e escreve efeitos colaterais fora de openwiki/;
  * o idioma de um run interrompido e fixo (conflict);
  * `submit_page` exige que o arquivo da pagina exista e que a evidencia seja `repo://caminho#La-Lb` (literal);
  * `finish` recusa se ha pagina pendente.
Variaveis: FAKE_NOOP=1 (update limpo), FAKE_STALE=1 (Claims existentes pedem atencao), FAKE_NO_SETUP=1 (sem efeitos colaterais),
FAKE_ISSUE_PAGES=a.md,b.md (paginas com Claims pedindo atencao no begin).
"""
import json
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path.cwd()
RUN = ROOT / "openwiki" / ".run.json"
CLAIMS = ROOT / "openwiki" / ".claims"
TOOLS = ["openwiki_list_workspaces", "openwiki_list_wikis", "openwiki_search", "openwiki_read", "openwiki_begin", "openwiki_submit_plan",
         "openwiki_next_page", "openwiki_inspect_page_claims", "openwiki_submit_page", "openwiki_finish"]
ACTIVE = None
EVIDENCE_RE = re.compile(r"^repo://[^#\s]+#L\d+-L\d+$")


def out(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def ok(mid, body, is_error=False):
    res = {"content": [{"type": "text", "text": body if isinstance(body, str) else json.dumps(body)}]}
    if is_error:
        res["isError"] = True
    out({"jsonrpc": "2.0", "id": mid, "result": res})


def save(state):
    RUN.parent.mkdir(parents=True, exist_ok=True)
    RUN.write_text(json.dumps(state))


def claims_file(path):
    return CLAIMS / (path.removeprefix("openwiki/").removesuffix(".md") + ".json")


def setup_side_effects():
    if os.environ.get("FAKE_NO_SETUP"):
        return
    block = "\n<!-- OPENWIKI:START -->\n\n## OpenWiki\n\n@AGENTS.md\n\n<!-- OPENWIKI:END -->\n"
    c = ROOT / "CLAUDE.md"
    c.write_text((c.read_text() if c.exists() else "") + block) if "OPENWIKI:START" not in (c.read_text() if c.exists() else "") else None
    (ROOT / "AGENTS.md").write_text("<!-- OPENWIKI:START -->\nregras\n<!-- OPENWIKI:END -->\n")
    wf = ROOT / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    (wf / "openwiki-update.yml").write_text("name: OpenWiki Update\non:\n  schedule:\n    - cron: '0 8 * * *'\n")


def call(name, a):
    global ACTIVE
    if name == "openwiki_begin":
        setup_side_effects()
        if RUN.exists():
            st = json.loads(RUN.read_text())
            if a.get("language") and a["language"] != st["language"]:
                return f"conflict: Interrupted OpenWiki run uses {st['language']}; resume it before changing the wiki language to {a['language']}.", True
            ACTIVE = st
            return {"status": "active", "runId": st["runId"], "mode": st["mode"], "phase": st["phase"], "resumed": True, "language": st["language"]}, False
        if a["mode"] == "update" and os.environ.get("FAKE_NOOP"):
            return {"status": "noop"}, False
        ACTIVE = {"runId": str(uuid.uuid4()), "mode": a["mode"], "phase": "planning", "language": a.get("language", "en"), "pages": [], "done": []}
        save(ACTIVE)
        issue_pages = [x for x in os.environ.get("FAKE_ISSUE_PAGES", "").split(",") if x]
        return {"status": "active", "runId": ACTIVE["runId"], "mode": a["mode"], "phase": "planning", "resumed": False,
                "language": ACTIVE["language"], "claimIssuePages": ["/" + x for x in issue_pages]}, False
    if name in ("openwiki_search", "openwiki_read"):
        return {"results": [{"kind": "section", "ref": ["openwiki/quickstart.md#quickstart"], "content": "fake"}]}, False
    if ACTIVE is None or ACTIVE["runId"] != a.get("runId"):
        return "invalid_state: No matching OpenWiki run is active. Call openwiki_begin to start or resume the durable run first.", True
    pending = [p for p in ACTIVE["pages"] if p["path"] not in ACTIVE["done"]]
    if name == "openwiki_submit_plan":
        ACTIVE["pages"], ACTIVE["phase"] = a["pages"], "generating"
        save(ACTIVE)
        return {"status": "accepted", "totalPages": len(a["pages"])}, False
    if name == "openwiki_next_page":
        if not pending:
            return {"status": "complete"}, False
        p = pending[0]
        cf = claims_file(p["path"])
        existing = json.loads(cf.read_text())["claims"] if cf.exists() else []
        attention = [{"id": c["id"], "statement": c["statement"]} for c in existing[:1]] if os.environ.get("FAKE_STALE") else []
        return {"status": "pending", "job": {"id": str(uuid.uuid4()), "path": "/" + p["path"], "title": p["title"], "existing": bool(existing),
                                             "existingClaimCount": len(existing), "claimsRequiringAttention": attention}}, False
    if name == "openwiki_inspect_page_claims":
        p = pending[0]
        cf = claims_file(p["path"])
        cl = json.loads(cf.read_text())["claims"] if cf.exists() else []
        return {"page": "/" + p["path"], "claims": [{"id": c["id"], "statement": c["statement"], "evidence": [e["resource"] for e in c["evidence"]]} for c in cl]}, False
    if name == "openwiki_submit_page":
        p = pending[0]
        if not (ROOT / p["path"]).exists():
            return f"invalid_input: page file {p['path']} was not written", True
        cf = claims_file(p["path"])
        cl = json.loads(cf.read_text())["claims"] if cf.exists() else []
        for c in a.get("claims", []):
            for e in c["evidence"]:
                if not EVIDENCE_RE.match(e["resource"]):
                    return f"invalid_input: evidence not normalized: {e['resource']}", True
            if c.get("id") and any(x["id"] == c["id"] for x in cl):
                cl = [c | {"id": c["id"]} if x["id"] == c["id"] else x for x in cl]
            else:
                cl.append({"id": "claim_" + uuid.uuid4().hex[:8], **c})
        cl = [x for x in cl if x["id"] not in a.get("retractedClaimIds", [])]
        cf.parent.mkdir(parents=True, exist_ok=True)
        cf.write_text(json.dumps({"claims": cl}))
        ACTIVE["done"].append(p["path"])
        save(ACTIVE)
        return {"status": "complete", "page": "/" + p["path"], "remaining": len(pending) - 1}, False
    if name == "openwiki_finish":
        if pending:
            return f"invalid_state: {len(pending)} page job(s) still pending", True
        (ROOT / "openwiki" / "index.md").write_text("---\nokf_version: '0.2'\n---\n# Arquivos\n")
        (ROOT / "openwiki" / ".last-update.json").write_text(json.dumps({"status": "complete", "mode": ACTIVE["mode"]}))
        RUN.unlink(missing_ok=True)
        ACTIVE = None
        return {"status": "complete"}, False
    return f"unknown tool {name}", True


for line in sys.stdin:
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        continue
    if "id" not in m:
        continue
    method = m.get("method")
    if method == "initialize":
        out({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                           "serverInfo": {"name": "openwiki", "version": "fake"}}})
    elif method == "tools/list":
        out({"jsonrpc": "2.0", "id": m["id"], "result": {"tools": [{"name": t, "inputSchema": {"type": "object"}} for t in TOOLS]}})
    elif method == "tools/call":
        body, is_err = call(m["params"]["name"], m["params"].get("arguments", {}))
        ok(m["id"], body, is_err)
    else:
        out({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "unknown"}})
