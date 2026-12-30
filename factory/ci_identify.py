#!/usr/bin/env python3
"""Identifica o que um PR/merge tocou e o que o CI/CD deve rodar. Somente biblioteca padrao.

Usado pelos workflows (.github/workflows/*.yml) e testado localmente. Regras de seguranca:
  * titulo e branch do PR sao entrada NAO CONFIAVEL: entram aqui como argumento (via variavel de ambiente
    no workflow, nunca interpolados num `run:`) e so saem como valores de um conjunto fechado
    (card validado por regex, categorias fixas, booleanos) - nunca texto livre em GITHUB_OUTPUT;
  * nao executa nada e nao escreve fora do arquivo de saida pedido.

Comandos:
  identify    --branch B --title T [--paths-file F]
                                                      -> JSON (e key=value em --github-output)
  wiki-check  [--root R]                              -> valida a wiki gerada pelo OpenWiki (JSON/frontmatter)
  wiki-drift  [--root R] [--head SHA] [--paths-file F]-> a wiki esta desatualizada em relacao ao codigo?
  report      --event E --card C --kinds K --factory R ... -> Markdown do comentario de PR (dominio fechado)
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

CARD_RE = re.compile(r"\bFF-\d{3,}\b")
BRANCH_CARD_RE = re.compile(r"factory/(FF-\d{3,})")
WIKI_DIR = "openwiki"
# categorias de caminho, em ordem de prioridade (o primeiro padrao que casar vence)
CATEGORIES = [
    ("workflows", (".github/",)),
    ("wiki", (f"{WIKI_DIR}/",)),
    ("agents", (".claude/", ".cursor/", ".mcp.json", "claude.md", "agents.md")),
    ("factory", ("factory/", "tools/review_rules", "tests/test_factory", "tests/test_hardening",
                 "tests/test_redteam", "tests/test_docs_after_qa", "tests/test_openwiki_driver",
                 "tests/test_ci_", "tests/test_workflows", "tests/fake_openwiki",
                 "tests/test_branch_wall", "tests/test_cursor_adapt", "tests/test_ingest_review",
                 "tests/test_ocr_delegate", "tests/test_prd_padrao", "tests/test_proof", "tests/test_retro",
                 "tests/test_review_rules", "tests/test_strict_allowlist", "tests/test_team_setup")),
    ("product", ("apps/", "packages/", "infra/", "src/", "tests/test_orders", "tests/test_product_")),
    ("docs", ("docs/", "readme.md")),
]
# o que, se mudar, deixa a wiki gerada potencialmente desatualizada
WIKI_SOURCE_KINDS = {"product", "factory", "agents"}


def norm(p):
    return re.sub(r"^(\./)+", "", p.strip()).replace("\\", "/")


def categorize(path):
    low = norm(path).casefold()
    for kind, prefixes in CATEGORIES:
        if any(low.startswith(p) for p in prefixes):
            return kind
    return "other"


def card_from(branch, title):
    """Card do PR: a branch `factory/FF-NNN` (exata) tem prioridade; senao o primeiro FF-NNN do titulo."""
    m = BRANCH_CARD_RE.fullmatch(branch or "")
    if m:
        return m.group(1)
    m = CARD_RE.search(title or "")
    return m.group(0) if m else ""


def identify(paths, branch="", title=""):
    paths = [norm(p) for p in paths if p.strip()]
    kinds = sorted({categorize(p) for p in paths})
    only_docs = bool(kinds) and set(kinds) <= {"wiki", "docs"}
    return {
        "card": card_from(branch, title),
        "kinds": kinds,
        "files": len(paths),
        "only_wiki": kinds == ["wiki"],
        "only_docs": only_docs,
        # so mudanca de docs/wiki dispensa os testes do produto; lista vazia (desconhecida) roda
        "run_product_tests": not only_docs,
        # dispensa so PR de produto (com ou sem docs/wiki); lista vazia, sem produto ou com outra coisa = roda
        "run_cross_platform": not ("product" in kinds and set(kinds) <= {"product", "docs", "wiki"}),
        "touches_workflows": "workflows" in kinds,
        "touches_agents": "agents" in kinds,
        "wiki_refresh": bool(set(kinds) & WIKI_SOURCE_KINDS),
    }


def github_output_lines(info):
    """Somente valores de dominio fechado: nada de texto livre do PR."""
    safe = {
        "card": info["card"] if CARD_RE.fullmatch(info["card"] or "") else "",
        "kinds": ",".join(k for k in info["kinds"] if re.fullmatch(r"[a-z]+", k)),
    }
    for k in ("only_wiki", "only_docs", "run_product_tests", "run_cross_platform", "touches_workflows", "touches_agents", "wiki_refresh"):
        safe[k] = "true" if info[k] else "false"
    return [f"{k}={v}" for k, v in safe.items()]


# ----------------------------------------------------------------------------- wiki
def check_wiki(root="."):
    """Problemas objetivos na wiki gerada: JSON invalido, pagina sem frontmatter, manifesto ausente."""
    base = Path(root) / WIKI_DIR
    if not base.is_dir():
        return {"ok": True, "present": False, "problems": []}
    problems = []
    for f in sorted(base.rglob("*.json")):
        try:
            json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            problems.append(f"{f.relative_to(root).as_posix()}: JSON invalido ({type(e).__name__})")
    pages = [p for p in base.rglob("*.md")]
    for p in pages:
        # index.md de subpasta e listagem gerada pelo OpenWiki (sem frontmatter por desenho); paginas de conteudo exigem.
        if p.name == "index.md" and p.parent != base:
            continue
        head = p.read_text(encoding="utf-8", errors="replace")[:4]
        if not head.startswith("---"):
            problems.append(f"{p.relative_to(root).as_posix()}: sem frontmatter")
    if pages and not (base / ".page-manifest.json").exists():
        problems.append(f"{WIKI_DIR}/.page-manifest.json ausente")
    if (base / ".run.json").exists():
        problems.append(f"{WIKI_DIR}/.run.json versionado (estado transiente de um run interrompido)")
    return {"ok": not problems, "present": True, "pages": len(pages), "problems": problems}


def wiki_drift(root, head, changed_paths):
    """A wiki e considerada desatualizada se algo fora dela (codigo/agentes/fabrica) mudou desde o ultimo update."""
    base = Path(root) / WIKI_DIR
    last = base / ".last-update.json"
    if not last.exists():
        return {"has_wiki": base.is_dir(), "stale": False, "reason": "sem .last-update.json"}
    try:
        data = json.loads(last.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"has_wiki": True, "stale": True, "reason": ".last-update.json ilegivel"}
    documented = data.get("gitHead", "")
    relevant = [p for p in map(norm, changed_paths) if categorize(p) in WIKI_SOURCE_KINDS]
    stale = bool(relevant) and documented != head
    return {"has_wiki": True, "stale": stale, "documented_head": documented[:12], "current_head": (head or "")[:12],
            "relevant_changes": len(relevant), "reason": "codigo mudou desde o ultimo update" if stale else "wiki em dia"}


# ---------------------------------------------------------------------------- relatorio
RESULTS = {"success": "passou", "failure": "FALHOU", "cancelled": "cancelado", "skipped": "nao se aplica", "": "nao executado"}
EVENTS = {"merged": "CI pos-merge"}
KIND_NAMES = {k for k, _ in CATEGORIES} | {"other"}


def render_report(event, card, kinds, results, run_url, flags):
    """Comentario de PR. Toda entrada e validada contra um conjunto fechado; texto livre do PR nunca entra."""
    event = event if event in EVENTS else "merged"
    card = card if CARD_RE.fullmatch(card or "") else ""
    kinds = [k for k in (kinds or []) if k in KIND_NAMES]
    res = {k: (v if v in RESULTS else "") for k, v in results.items()}
    run_url = run_url if re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/\d+", run_url or "") else ""
    icon = lambda v: "OK" if v == "success" else ("--" if v in ("skipped", "") else "XX")
    lines = [f"### Software Factory - {EVENTS[event]}", "",
             f"**Card:** {card or 'nao identificado'} | **Tipos de mudanca:** {', '.join(kinds) or 'nenhum'}", "",
             "| Verificacao | Resultado |", "|---|---|"]
    # lint e wiki: passos do post-merge
    names = {"factory": "factory-tests (travas da fabrica)",
             "lint": "workflow-lint (seguranca dos workflows)", "wiki": "wiki-check (integridade da wiki)"}
    for key, label in names.items():
        if key in res:
            lines.append(f"| {label} | [{icon(res[key])}] {RESULTS[res[key]]} |")
    # o post-merge nao executa os testes do produto, entao nunca os da como aprovados
    lines.append("| product-tests (produto) | [--] NOT_RUN aqui: rodam no workflow CI, no push para a main |")
    lines.append("")
    if run_url:
        ci_url = run_url.split("/actions/")[0] + "/actions/workflows/ci.yml?query=branch%3Amain"
        lines += [f"Execucao: {run_url}", f"Testes do produto (CI da main): {ci_url}"]
    if flags.get("touches_workflows"):
        lines += ["", "**Atencao:** este PR altera `.github/` (workflows). Revise manualmente: workflows sao superficie de escrita e de segredos."]
    if flags.get("touches_agents"):
        lines += ["", "Este PR altera instrucoes/hooks de agentes (`.claude/`, `.cursor/`, `CLAUDE.md`, `AGENTS.md`, `.mcp.json`)."]
    if event == "merged" and flags.get("wiki_refresh"):
        lines += ["", "O codigo mudou: o workflow `openwiki-update` verifica a deriva da wiki e, se houver chave de provedor configurada, abre um PR **em rascunho** com a wiki atualizada."]
    failed = [names[k] for k, v in res.items() if v == "failure"]
    if failed:
        lines += ["", "**Falhas:** " + "; ".join(failed)]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------ CLI
def read_paths(path_file):
    if path_file:
        return Path(path_file).read_text(encoding="utf-8").splitlines()
    return [] if sys.stdin.isatty() else sys.stdin.read().splitlines()


def emit_github_output(lines):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ci_identify")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("identify")
    a.add_argument("--branch", default=os.environ.get("CI_BRANCH", ""))
    a.add_argument("--title", default=os.environ.get("CI_PR_TITLE", ""))
    a.add_argument("--paths-file")
    a.add_argument("--github-output", action="store_true")
    w = sub.add_parser("wiki-check")
    w.add_argument("--root", default=".")
    r = sub.add_parser("report")
    r.add_argument("--event", default="merged")
    r.add_argument("--card", default="")
    r.add_argument("--kinds", default="")
    r.add_argument("--run-url", default="")
    for k in ("factory", "lint", "wiki"):
        r.add_argument(f"--{k}")
    for k in ("touches-workflows", "touches-agents", "wiki-refresh"):
        r.add_argument(f"--{k}", default="false")
    d = sub.add_parser("wiki-drift")
    d.add_argument("--root", default=".")
    d.add_argument("--head", default=os.environ.get("GITHUB_SHA", ""))
    d.add_argument("--paths-file")
    d.add_argument("--github-output", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "identify":
        info = identify(read_paths(args.paths_file), args.branch, args.title)
        print(json.dumps(info, ensure_ascii=False))
        if args.github_output:
            emit_github_output(github_output_lines(info))
        return 0
    if args.cmd == "report":
        results = {k: getattr(args, k) for k in ("factory", "lint", "wiki")
                   if getattr(args, k) is not None}
        flags = {k.replace("-", "_"): getattr(args, k.replace("-", "_")) == "true" for k in ("touches-workflows", "touches-agents", "wiki-refresh")}
        sys.stdout.write(render_report(args.event, args.card, [k for k in args.kinds.split(",") if k], results, args.run_url, flags))
        return 0
    if args.cmd == "wiki-check":
        r = check_wiki(args.root)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r["ok"] else 1
    r = wiki_drift(args.root, args.head, read_paths(args.paths_file))
    print(json.dumps(r, ensure_ascii=False))
    if args.github_output:
        emit_github_output([f"stale={'true' if r['stale'] else 'false'}", f"has_wiki={'true' if r['has_wiki'] else 'false'}"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
