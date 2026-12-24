#!/usr/bin/env python3
"""Software Factory - auditoria de trabalho perdido no merge.

Caso real que motivou este script: um PR foi mesclado DENTRO da branch de outro PR que ja tinha
entrado na branch principal. O GitHub mostrou os dois como MERGED, mas o segundo nunca chegou a
branch de integracao e ficou meses esquecido.

Le os PRs mesclados (JSON do `gh`, pela entrada padrao) e confere, so com leitura do git local,
se cada PR chegou a branch alvo: ou o commit da cabeca do PR, ou o commit de merge, precisa ser
ancestral do alvo. O que nao chegou sai na lista de "possivelmente perdidos".

Uso (o gh e chamado por quem roda, nunca por este script):
    git fetch origin
    gh pr list --state merged --limit 300 --json number,title,headRefName,headRefOid,baseRefName,mergeCommit,mergedAt \\
      | python3 factory/audit_merged.py --target origin/develop [--json]

PR ja tratado por outro caminho (ex.: conteudo resgatado em commit novo) sai com `--ignore N`
(repetivel); ele aparece como "ignorado" no relatorio, para nao sumir de vista.

Codigo de saida: 0 sem achados, 1 com PRs possivelmente perdidos, 2 entrada ou repositorio invalidos.
Somente biblioteca padrao; nao grava nada, nao chama rede.
"""
import argparse
import json
import re
import subprocess
import sys

SHA_RE = re.compile(r"[0-9a-f]{7,40}")


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def has_commit(sha, cwd=None):
    return bool(sha) and git("cat-file", "-e", f"{sha}^{{commit}}", cwd=cwd).returncode == 0


def is_ancestor(sha, target, cwd=None):
    return git("merge-base", "--is-ancestor", sha, target, cwd=cwd).returncode == 0


def audit(prs, target, cwd=None):
    """Devolve (perdidos, sem_dados). Um PR conta como entregue se a cabeca OU o commit de merge
    estiver no alvo (o commit de merge cobre squash e rebase)."""
    lost, unknown = [], []
    for pr in prs:
        head = (pr.get("headRefOid") or "").lower()
        merge = ((pr.get("mergeCommit") or {}).get("oid") or "").lower()
        shas = [x for x in (head, merge) if SHA_RE.fullmatch(x or "")]
        present = [x for x in shas if has_commit(x, cwd)]
        if not present:
            unknown.append(pr)  # commits ausentes do clone local: rode `git fetch` (ou a branch foi apagada sem merge real)
            continue
        if any(is_ancestor(x, target, cwd) for x in present):
            continue
        lost.append(pr)
    return lost, unknown


def main(argv=None):
    ap = argparse.ArgumentParser(prog="audit_merged")
    ap.add_argument("--target", required=True, help="branch que deveria conter todo PR mesclado (ex.: origin/develop)")
    ap.add_argument("--repo", default=None, help="diretorio do repositorio (padrao: diretorio atual)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--ignore", type=int, action="append", default=[],
                    help="numero de PR ja tratado por outro caminho (repetivel)")
    a = ap.parse_args(argv)
    if git("rev-parse", "--verify", "-q", a.target, cwd=a.repo).returncode != 0:
        print(f"ERRO: alvo {a.target!r} nao existe neste repositorio (rode git fetch)", file=sys.stderr)
        return 2
    try:
        prs = json.loads(sys.stdin.read() or "[]")
        if not isinstance(prs, list) or not all(isinstance(p, dict) for p in prs):
            raise ValueError("esperado uma lista de PRs")
    except ValueError as e:
        print(f"ERRO: entrada invalida: {e}", file=sys.stderr)
        return 2
    lost, unknown = audit(prs, a.target, a.repo)
    ignored = [p for p in lost if p.get("number") in set(a.ignore)]
    lost = [p for p in lost if p.get("number") not in set(a.ignore)]
    if a.json:
        print(json.dumps({"target": a.target, "checked": len(prs), "lost": lost, "unknown": unknown, "ignored": ignored},
                         ensure_ascii=False, indent=1))
    else:
        print(f"{len(prs)} PR(s) mesclado(s) conferido(s) contra {a.target}")
        for p in lost:
            print(f"POSSIVELMENTE PERDIDO: #{p.get('number')} {p.get('title', '')!r} "
                  f"(mesclado em {p.get('baseRefName')!r}, cabeca {(p.get('headRefOid') or '')[:8]}) nao esta em {a.target}")
        for p in unknown:
            print(f"SEM DADOS: #{p.get('number')} commits ausentes do clone local (git fetch?)")
        for p in ignored:
            print(f"ignorado (--ignore): #{p.get('number')} {p.get('title', '')!r}")
        if not lost and not unknown:
            print("nenhum PR perdido")
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())
