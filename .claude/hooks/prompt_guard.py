#!/usr/bin/env python3
"""UserPromptSubmit: segredo de formato conhecido nunca entra no contexto nem na trilha."""
import sys

from _common import STRONG_SECRET_RE, read_input


def main():
    prompt = read_input(required=True).get("prompt", "")
    if STRONG_SECRET_RE.search(prompt):
        print("[Software Factory] Pedido bloqueado: contem algo com formato de segredo (chave/token). "
              "Remova o segredo e descreva o pedido sem ele; revogue a credencial se for real.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
    sys.exit(0)
