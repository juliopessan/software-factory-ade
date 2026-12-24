"""Regras de revisao por caminho (FF-003). So stdlib, deterministico, sem rede, sem escrita.

Glob: caminhos em '/', './' inicial removido. '*' e '?' nao cruzam '/'.
'**' como segmento inteiro casa zero ou mais segmentos ('src/api/**' casa
'src/api/a.py' e 'src/api/x/y.py'; 'a/**/b' casa 'a/b' e 'a/x/y/b').
Uso: python3 tools/review_rules.py CAMINHO... -> JSON na saida.
"""
import json
import re
import sys
from pathlib import Path

DEFAULT_RULES = Path(__file__).resolve().parent.parent / "docs" / "specs" / "review-rules.json"


class RulesError(ValueError):
    pass


def normalize(p):
    p = str(p).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _seg(s):
    return "".join("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c) for c in s)


def glob_to_regex(glob):
    parts = normalize(glob).split("/")
    out = ""
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == "**":
            out += ".*" if last else "(?:[^/]+/)*"
        else:
            out += _seg(part) + ("" if last else "/")
    return re.compile("^" + out + "$")


def load_rules(rules_file=DEFAULT_RULES):
    try:
        data = json.loads(Path(rules_file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise RulesError(f"arquivo de regras invalido: {e}")
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        raise RulesError("arquivo de regras invalido: esperado objeto com lista 'rules'")
    seen = set()
    for i, r in enumerate(rules):
        if not isinstance(r, dict):
            raise RulesError(f"regra #{i} nao e objeto")
        for k in ("id", "glob", "text"):
            if not isinstance(r.get(k), str) or not r[k].strip():
                raise RulesError(f"regra #{i}: campo '{k}' ausente ou vazio")
        if r["id"] in seen:
            raise RulesError(f"id duplicado: {r['id']}")
        seen.add(r["id"])
    return rules


def rules_for(paths, rules_file=DEFAULT_RULES):
    """Regras que casam com ao menos um caminho; ordem do arquivo, sem duplicata."""
    norm = [normalize(p) for p in paths]
    return [r for r in load_rules(rules_file)
            if any(glob_to_regex(r["glob"]).match(p) for p in norm)]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        print(json.dumps(rules_for(argv), ensure_ascii=False, indent=2))
    except RulesError as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
