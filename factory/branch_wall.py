#!/usr/bin/env python3
"""Le as regras ativas da main e aponta o furo. Nao cria nem altera ruleset.

Entrada: JSON de GET /repos/{owner}/{repo}/rules/branches/main.
Lista vazia, regra faltando ou check obrigatorio de fora = falha.
"""
import argparse
import json
import sys
from pathlib import Path

REQUIRED_CHECKS = ("travas", "factory-tests", "product-tests")


def gaps(rules):
    if not isinstance(rules, list):
        return ["resposta da API nao e uma lista de regras"]
    by = {}
    for rule in rules:
        if isinstance(rule, dict) and isinstance(rule.get("type"), str):
            params = rule.get("parameters") if isinstance(rule.get("parameters"), dict) else {}
            by.setdefault(rule["type"], params)
    found = []
    if "pull_request" not in by:
        found.append("main nao exige pull request")
    else:
        count = by["pull_request"].get("required_approving_review_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            found.append("main nao declara quantas aprovacoes o pull request exige")
    if "non_fast_forward" not in by:
        found.append("main permite force-push")
    if "deletion" not in by:
        found.append("main permite apagar a branch")
    checks = by.get("required_status_checks")
    if checks is None:
        found.append("main nao exige checks de status")
    else:
        contexts = set()
        for item in checks.get("required_status_checks") or []:
            if isinstance(item, dict) and isinstance(item.get("context"), str):
                contexts.add(item["context"])
            elif isinstance(item, str):
                contexts.add(item)
        missing = [name for name in REQUIRED_CHECKS if name not in contexts]
        if missing:
            found.append("checks obrigatorios ausentes: " + ", ".join(missing))
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description="Confere a parede ativa da main")
    parser.add_argument("--rules", required=True, help="arquivo JSON das regras ativas")
    args = parser.parse_args(argv)
    try:
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"regras ilegíveis: {exc}", file=sys.stderr)
        return 1
    found = gaps(rules)
    if found:
        for item in found:
            print(item, file=sys.stderr)
        return 1
    print("parede da main ativa")
    return 0


if __name__ == "__main__":
    sys.exit(main())
