"""Utilitarios dos hooks da Software Factory (somente biblioteca padrao)."""
import json
import os
import sys
from pathlib import Path

PROJECT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
FACTORY_DIR = PROJECT / "factory"
sys.path.insert(0, str(FACTORY_DIR))

GUARDS = {"bash_guard.py", "scope_guard.py", "prompt_guard.py", "budget_guard.py"}

try:
    from factory import STRONG_SECRET_RE  # noqa: E402, F401 - fonte unica de verdade para deteccao de segredos
except Exception as e:
    # sem isto o Python sai com 1, que o Claude Code trata como erro NAO bloqueante: o guard abriria
    STRONG_SECRET_RE = None
    if Path(sys.argv[0]).name in GUARDS:
        print(f"[Software Factory] BLOQUEADO: factory.py nao carrega ({type(e).__name__}: {e}); falha fechada. "
              "Conserte factory/factory.py num terminal fora do agente (ex.: git checkout -- factory/factory.py).", file=sys.stderr)
        sys.exit(2)


def factory_home():
    return Path(os.environ["FACTORY_HOME"]) if os.environ.get("FACTORY_HOME") else FACTORY_DIR


def read_input(required=False):
    """required: guard que autoriza algo recusa entrada ilegivel em vez de tratar como vazia."""
    try:
        data = json.load(sys.stdin)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    if required:
        deny("entrada do hook ilegivel (esperado um objeto JSON): falha fechada")
    return {}


def deny(msg):
    """Bloqueia a chamada: exit 2 + stderr volta como feedback ao modelo."""
    print(f"[Software Factory] BLOQUEADO: {msg}", file=sys.stderr)
    sys.exit(2)
