#!/usr/bin/env python3
"""Software Factory - quadro, trilha e gates deterministicos.

Os agentes decidem; este script GARANTE as regras. Ele nunca executa shell,
build ou suite de testes do produto: so le e grava estado em factory/.
Somente biblioteca padrao. Estado em $FACTORY_HOME (padrao: pasta deste arquivo).

Limite estrutural (documentado em docs/specs/factory-spec.md): `--actor` e declarativo.
A identidade real dos agentes vem das `tools` de cada agente e dos hooks do harness;
o gate humano vem da regra `ask` do settings.json. Aqui ficam as regras que nao dependem disso.
"""
import argparse
import contextlib
import hashlib
import hmac
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # macOS/Linux
    msvcrt = None

import ci_identify
import ci_results

ROOT = Path(os.environ.get("FACTORY_HOME") or Path(__file__).resolve().parent)
CARDS = ROOT / "cards"
SPECS = ROOT / "specs"
REPORTS = ROOT / "reports"
TRAIL = ROOT / "trail.jsonl"
DISPATCH = ROOT / "dispatch.jsonl"
LOCK = ROOT / ".lock"

COLUMNS = ["backlog", "ready", "build", "qa", "review", "blocked", "done"]
GATES = ["implementation", "merge", "release"]
# colunas em que cada gate pode ser suspenso/decidido
GATE_COLUMNS = {"implementation": {"ready"}, "merge": {"review"}, "release": {"review"}}
OWNERS = {"frontend", "backend", "integrations", "docs"}
STATUSES = {"PASS", "FAIL", "NOT_RUN"}
KINDS = {"read", "ci", "observed", "operator"}
EXECUTED_KINDS = {"ci", "observed"}  # unicas que contam como execucao observada
DELIVERY_KINDS = {"issue", "workitem", "draft-pr", "pr", "comment", "branch"}  # allowlist: nao existe 'merge'
ROLES = {"chief-of-staff", "architect", "frontend", "backend", "integrations",
         "qa", "security", "docs", "builder", "pr-review", "client-agent"}
# tipos de evidencia que cada papel pode declarar como PASS (FAIL e NOT_RUN sempre valem)
ROLE_PASS_KINDS = {"qa": {"read", "ci"}, "security": {"read"}, "pr-review": {"read", "ci"},
                   "integrations": {"observed"}, "docs": {"read"},
                   "client-agent": {"observed", "ci"}}
# areas sempre proibidas em fatia/escrita de card (.git e estado da Factory; codigo da fabrica/hooks/workflows pode ter fatia explicita)
STATE_PATHS = ("factory/cards", "factory/specs", "factory/reports",
               "factory/trail.jsonl", "factory/dispatch.jsonl", "factory/.lock", "factory/.guard")
FORBIDDEN_WRITE = (".git",) + STATE_PATHS
# papeis que precisam ter relatorio na rodada atual para o card ir a review (NOT_RUN explicito vale; omissao nao)
REVIEW_ROLES = ("qa", "security")
MAX_WAVE = 5
GUARD_FRESH_S = 300  # o bash_guard marca factory/.guard logo antes de cada chamada ao CLI
MAX_ATTEMPTS = 2
DEFAULT_CONFIG = {"docs_after_qa": False, "max_agents_per_card": 12, "wiki_dir": "openwiki",
                  "review_diff_from_branch": False, "base_branch": "origin/main", "id_from_git": False}
REPO = Path(__file__).resolve().parent.parent  # raiz do repositorio (git)
DOCS_CHECK = "openwiki-update"
# instrucoes que o OpenWiki altera ao iniciar, e o bloco que ele insere nelas
WIKI_DOCS = ("CLAUDE.md", "AGENTS.md")
WIKI_WORKFLOW = ".github/workflows/openwiki-update.yml"
WIKI_BLOCK_RE = re.compile(rb"(\r?\n)?<!-- OPENWIKI:START -->.*?<!-- OPENWIKI:END -->(\r?\n)?", re.S)
CI_WORKFLOW = ".github/workflows/ci.yml"  # unico workflow cujo resultado prova criterio
CI_RESULT_JOBS = ("factory-tests", "product-tests")  # publicam o resultado de cada teste (ci_results)
# criterio que se prova lendo; todo o resto e comportamento e so vale executado
READ_SCOPES = ("escopo", "documento", "configuracao")
READ_CRITERION_RE = re.compile(r"\[leitura:(" + "|".join(READ_SCOPES) + r")\]\s*\S")
CI_CHECK = "ci-pr"  # todos os checks obrigatorios do PR com success (vale tambem em card so de docs)
PR_KINDS = ("pr", "draft-pr")
RUN_URL_RE = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})"
                        r"/actions/runs/([1-9][0-9]{0,19})(?:/(?:job|attempts)/[0-9]+)?/?")
PR_URL_RE = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})"
                       r"/pull/([1-9][0-9]{0,9})/?")
# o userinfo do https (token de runner) e casado fora dos grupos: descartado, nunca sai daqui
ORIGIN_RE = re.compile(r"(?:https://(?:[^/?#@\\\s]*@)?github\.com/|ssh://git@github\.com/|git@github\.com:)"
                       r"([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?", re.I)

STRONG_SECRET_RE = re.compile(
    r"(AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}"
    r"|(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}|sk_(live|test)_[A-Za-z0-9]{16,}|npm_[A-Za-z0-9]{30,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)
SECRET_RE = re.compile(
    STRONG_SECRET_RE.pattern + r"|(?i:password|passwd|senha|secret|token|api[_-]?key)[\"']?\s*[:=]\s*\S+"
)
FORCE_PUSH_RE = re.compile(r"(force[- ]?push|push\s+(-f|--force)|--force-with-lease|reescrever hist)", re.I)
CARD_ID_RE = re.compile(r"FF-\d{3,}")
SECRET_REMOVED = "[removido: continha segredo]"
MAX_UNBLOCKS = 2  # idas a build por desbloqueio, por card
FREE_SLICE_UNBLOCKS = 2  # refazer fatias sem pessoa
# (prefixo de blocked_reason, origem, destino, exige pessoa): pelo texto, para valer em card antigo
BLOCK_ORIGINS = (
    ("pedido vago", "vago", "backlog", False),
    ("segredo detectado no pedido", "segredo", "backlog", False),
    ("pedido de force-push", "force-push", "backlog", False),
    ("fatias cobrem o mesmo lugar", "fatias", "ready", False),
    ("gate implementation recusado", "gate-implementation", "ready", True),
    ("gate merge recusado", "gate-merge", "build", True),
    ("gate release recusado", "gate-release", "build", True),
    ("limite de ", "limite", "build", True),
)
# valor com cara de senha (letras e digitos, 6+): mascarado, nao recusado, para nao barrar relatorio
# que so cita o nome do campo ("token: ausente", "api_key: str")
ASSIGN_SECRET_RE = re.compile(
    r"(?i)((?:password|passwd|senha|secret|token|api[_-]?key)['\"]?\s*[:=]\s*['\"]?)"
    r"(?![$<{*%\[])(?=[^\s'\",;]*[a-z])(?=[^\s'\",;]*\d)[^\s'\",;]{6,}")
# so para nome de arquivo vindo do git: qualquer valor atribuido a campo de segredo sai, ate o fim do nome
NAME_ASSIGN_RE = re.compile(
    r"(?is)((?:password|passwd|senha|secret|token|api[_-]?key)[\w.\s-]*(?:['\"]\s*)?[:=]\s*).+")
# em URL o nome do parametro basta: o valor e credencial mesmo so com letras ou codificado
SECRET_NAME_RE = re.compile(r"(?i)password|passwd|senha|secret|token|api[_-]?key|signature|^sig$")
USERINFO_RE = re.compile(r"(://)[^/?#\s\"'<>:@]*:[^/?#\s\"'<>]+@")  # https://usuario:senha@host
URL_PARAM_RE = re.compile(r"([?&#]([^=&#?\s]+)=)([^&#\s\"'<>]+)")
URL_NAME_RE = re.compile(r"[?&#]([^=&#?\s]+)=(?=[^&#\s\"'<>])")  # sem consumir o valor: acha os aninhados


class FactoryError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def config():
    """factory/config.json (versionado). Sem arquivo: docs_after_qa desligado."""
    try:
        data = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    return {**DEFAULT_CONFIG, **{k: v for k, v in data.items() if k in DEFAULT_CONFIG}}


@contextlib.contextmanager
def locked():
    """Lock exclusivo do estado (varios agentes em paralelo escrevem via CLI/MCP)."""
    ROOT.mkdir(parents=True, exist_ok=True)
    if fcntl is None and msvcrt is None:
        raise FactoryError("sem mecanismo de lock (fcntl/msvcrt): recuso escrever o estado sem exclusao mutua")
    with LOCK.open("a+b") as f:
        if fcntl is not None:
            fcntl.flock(f, fcntl.LOCK_EX)
        else:  # Windows: trava 1 byte; LK_LOCK tenta ~10s e levanta OSError, entao repete ate conseguir
            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    continue
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(f, fcntl.LOCK_UN)
            else:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


# -------------------------------------------------------------- normalizacao
def slug(text):
    """NFKC + casefold + tudo que nao e letra/numero vira '-': derruba variacoes de caixa/unicode/invisiveis."""
    return re.sub(r"[\W_]+", "-", unicodedata.normalize("NFKC", str(text)).casefold()).strip("-")


def secret_name(name):
    return bool(SECRET_NAME_RE.search(unquote(unquote(name))))


def _mask_param(m):
    head, name, value = m.groups()
    # parametro dentro do valor (next=...): o valor inteiro sai
    nested = any(secret_name(n) for v in (value, unquote(value), unquote(unquote(value)))
                 for n in URL_NAME_RE.findall(v))
    return head + "[removido]" if nested or secret_name(name) else m.group(0)


def credential_in_ref(ref):
    """Referencia com credencial, mesmo codificada com %: recusada (mascarar quebraria a referencia)."""
    return any(ASSIGN_SECRET_RE.search(t) or USERINFO_RE.search(t)
               or any(secret_name(n) for n in URL_NAME_RE.findall(t))
               for t in (ref, unquote(ref), unquote(unquote(ref))))


def mask_secrets(value):
    """Troca o valor com cara de senha (atribuicao ou parametro de URL) por [removido], em qualquer profundidade."""
    if isinstance(value, str):
        value = USERINFO_RE.sub(r"\1[removido]@", value)  # antes: a atribuicao levaria o host junto
        return URL_PARAM_RE.sub(_mask_param, ASSIGN_SECRET_RE.sub(r"\1[removido]", value))
    if isinstance(value, list):
        return [mask_secrets(v) for v in value]
    if isinstance(value, dict):
        return {k: mask_secrets(v) for k, v in value.items()}
    return value


def has_strong_secret(value):
    """Procura nas strings originais: no JSON escapado a quebra de linha vira '\\n' e esconde a chave."""
    if isinstance(value, str):
        return bool(STRONG_SECRET_RE.search(value))
    if isinstance(value, list):
        return any(has_strong_secret(v) for v in value)
    if isinstance(value, dict):
        return any(has_strong_secret(k) or has_strong_secret(v) for k, v in value.items())
    return False


def is_human(by):
    """Humano = nome nao vazio que nao se parece com nenhum papel de agente.
    Se FACTORY_HUMANS (lista separada por virgula) estiver definida, vira allowlist."""
    n = slug(by)
    if not n:
        return False
    if any(n == r or n.startswith(r + "-") or n.endswith("-" + r) for r in map(slug, ROLES)):
        return False
    allow = [slug(h) for h in os.environ.get("FACTORY_HUMANS", "").split(",") if slug(h)]
    return n in allow if allow else True


def is_url(ref):
    """URL http(s) com host de verdade (sem espacos, sem 'https://' vazio)."""
    if not isinstance(ref, str) or re.search(r"\s", ref):
        return False
    u = urlparse(ref)
    return u.scheme in ("http", "https") and bool(u.hostname)


# Segmento de rota dinamica do Next.js: [param], [...param] ou [[...param]].
# Colchete fora desse formato continua invalido (pode ser classe de glob).
_NEXT_DYNAMIC_SEGMENT = re.compile(r"\[(\.\.\.)?[a-z][a-z0-9_]*\]|\[\[\.\.\.[a-z][a-z0-9_]*\]\]")


def canon(path):
    """Caminho canonico (posix, casefold, sem '..'/absoluto/glob). None = invalido.
    Colchetes so valem como segmento inteiro de rota dinamica do Next.js (Software-Factory#17)."""
    if not isinstance(path, str):
        return None
    p = unicodedata.normalize("NFKC", path).strip().replace("\\", "/").casefold()
    if not p or p.startswith(("/", "~")) or re.search(r"[*?{}\x00-\x1f:]", p):
        return None
    if ("[" in p or "]" in p) and not all(
        _NEXT_DYNAMIC_SEGMENT.fullmatch(seg) for seg in p.split("/") if "[" in seg or "]" in seg
    ):
        return None
    n = posixpath.normpath(p)
    if n in (".", "") or n == ".." or n.startswith("../") or ".." in n.split("/"):
        return None
    return n


def within(child, parent):
    return child == parent or child.startswith(parent + "/")


def overlaps(a, b):
    ca, cb = canon(a), canon(b)
    if ca is None or cb is None:
        return True  # conservador: caminho invalido nunca e "disjunto"
    return within(ca, cb) or within(cb, ca)


def scope_violations(card, paths, owner=None, not_owner=None):
    """Caminhos fora das fatias do card, ou em areas sempre proibidas.
    owner/not_owner restringem quais fatias valem (builder: nao-docs; docs: so docs)."""
    slices = [s for s in card["slices"] if (owner is None or s["owner"] == owner) and (not_owner is None or s["owner"] != not_owner)]
    allowed = [c for c in (canon(p) for s in slices for p in s["paths"]) if c]
    bad = []
    for p in paths:
        c = canon(p)
        if c is None:
            bad.append(f"{p} (caminho invalido)")
        elif any(within(c, f) for f in FORBIDDEN_WRITE):
            bad.append(f"{p} (area proibida)")
        elif not any(within(c, a) for a in allowed):
            bad.append(f"{p} (fora das fatias)")
    return bad


# ------------------------------------------------------------------ trilha
def _digest(prev, core):
    msg = (prev + json.dumps(core, sort_keys=True, ensure_ascii=False)).encode()
    key = os.environ.get("FACTORY_TRAIL_KEY")
    return hmac.new(key.encode(), msg, hashlib.sha256).hexdigest() if key else hashlib.sha256(msg).hexdigest()


def _trail_lines():
    if not TRAIL.exists():
        return []
    return [l for l in TRAIL.read_text(encoding="utf-8").splitlines() if l.strip()]


def trail(card_id, actor, event, detail=""):
    """Append-only e encadeada por hash (HMAC se FACTORY_TRAIL_KEY): alterar o passado quebra verify_trail."""
    TRAIL.parent.mkdir(parents=True, exist_ok=True)
    lines = _trail_lines()
    try:
        last = json.loads(lines[-1]) if lines else {}
        if not isinstance(last, dict):
            raise ValueError("ultima linha nao e objeto JSON")
        prev = last.get("hash", "")
    except (json.JSONDecodeError, ValueError):
        raise FactoryError("trilha corrompida: recuse novas escrituras e investigue (verify-trail)")
    core = {"ts": now(), "card": card_id, "actor": actor, "event": event, "detail": detail}
    entry = dict(core, prev=prev, hash=_digest(prev, core))
    with TRAIL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def verify_trail(anchor=None, strict=False):
    """Integridade da cadeia. `anchor` = hash conhecido (guardado fora do alcance dos agentes):
    se sumiu, o historico foi truncado ou reescrito. `strict` proibe linhas sem hash."""
    lines = _trail_lines()
    if not lines:
        if all_cards():
            return {"ok": False, "broken_at": 0, "reason": "trilha ausente/vazia com cards existentes"}
        return {"ok": True, "chained": 0, "legacy_unchained": 0, "head": ""}
    prev, chained, legacy, seen = "", 0, 0, set()
    for i, line in enumerate(lines, 1):
        try:
            e = json.loads(line)
            if not isinstance(e, dict):
                raise ValueError
        except (json.JSONDecodeError, ValueError):
            return {"ok": False, "broken_at": i, "reason": "linha ilegivel (truncada ou com lixo)"}
        if "hash" not in e:
            if chained:
                return {"ok": False, "broken_at": i, "reason": "linha sem hash apos trecho encadeado"}
            legacy += 1
            continue
        core = {k: v for k, v in e.items() if k not in ("prev", "hash")}
        if e.get("prev") != prev or not hmac.compare_digest(str(e["hash"]), _digest(prev, core)):
            return {"ok": False, "broken_at": i, "reason": "hash nao confere (linha alterada, removida ou reordenada)"}
        prev, chained = e["hash"], chained + 1
        seen.add(prev)
    if strict and legacy:
        return {"ok": False, "broken_at": 0, "reason": f"{legacy} linha(s) sem hash (modo strict)"}
    if anchor and anchor not in seen:
        return {"ok": False, "broken_at": 0, "reason": "ancora nao encontrada: historico truncado ou reescrito"}
    return {"ok": True, "chained": chained, "legacy_unchained": legacy, "head": prev}


# ------------------------------------------------------------------- cards
def card_path(card_id):
    return CARDS / f"{card_id}.json"


def load(card_id):
    if not isinstance(card_id, str) or not CARD_ID_RE.fullmatch(card_id):
        raise FactoryError(f"id de card invalido: {card_id!r}")
    p = card_path(card_id)
    if not p.exists():
        raise FactoryError(f"card {card_id} nao existe")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise FactoryError(f"card {card_id} corrompido")


def save(card):
    CARDS.mkdir(parents=True, exist_ok=True)
    tmp = card_path(card["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, card_path(card["id"]))


def all_cards():
    out = []
    for p in sorted(CARDS.glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue  # um card corrompido nao paralisa a Factory (ver corrupt_cards)
    return out


def corrupt_cards():
    bad = []
    for p in sorted(CARDS.glob("*.json")):
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            bad.append(p.stem)
    return bad


def git_ids():
    """Numeros FF-NNN ja usados no git (branches e titulos de commit). O estado da Factory nao e versionado:
    sem isto um clone novo recomeca em FF-001 e repete ids de cards antigos. Sem git, lista vazia."""
    if not config()["id_from_git"]:
        return []
    nums = []
    for args in (("for-each-ref", "--format=%(refname)"), ("log", "--all", "--format=%s")):
        try:
            r = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, timeout=30)
        except (subprocess.TimeoutExpired, OSError):
            continue
        if r.returncode == 0:
            nums += [int(n) for n in re.findall(r"\bFF-(\d{3,5})\b", r.stdout.decode("utf-8", "replace"))]
    return nums


def next_id():
    nums = [int(c["id"].split("-")[1]) for c in all_cards()] + git_ids()
    nums += [int(m.group(1)) for l in _trail_lines() for m in [re.search(r'"card": "FF-(\d+)"', l)] if m]
    return f"FF-{(max(nums) + 1) if nums else 1:03d}"


def require_mutable(card):
    if card["column"] == "done":
        raise FactoryError(f"{card['id']} esta em 'done' e e imutavel")


def block(card, actor, reason):
    require_mutable(card)
    card["column"] = "blocked"
    card.pop("verified", None)  # saiu da rodada; a volta verifica de novo
    card.pop("qa_sha", None)
    card["blocked_reason"] = reason
    save(card)
    trail(card["id"], actor, "blocked", reason)
    return reason


# --------------------------------------------------------------- evidencia
def check_key(check):
    return slug(check)


def is_product_tests(check):
    k = check_key(check)
    return "product" in k and "test" in k


def new_round(card):
    """O codigo vai mudar (rework/replan): a evidencia ja registrada passa a ser da rodada anterior e as
    decisoes de merge/release voltam a pendente. Aprovacao humana vale para o codigo que a pessoa viu."""
    card["evidence_since"] = len(card["evidence"])
    for g in ("merge", "release"):
        card["gates"][g] = "pending"
    card.pop("merge_proof", None)
    card.pop("verified", None)
    card.pop("qa_sha", None)
    card["delivery_since"] = len(card["delivery"])  # PR entregue antes nao prova o codigo novo


def round_start(card):
    """Inicio do que vale para o codigo atual: ultimo rework/replan ou ultima entrada em qa."""
    return max(card.get("evidence_since", 0), card.get("qa_since", 0))


def effective(card):
    """Ultima evidencia de cada checagem. Um FAIL so e substituido por quem o registrou
    (ou pelo chief-of-staff): outro papel nao apaga a falha de um colega.
    PASS de rodada anterior (antes do ultimo rework/replan) vale NOT_RUN ate ser refeito; FAIL continua vigente.
    Excecao: PASS do integrations (issue/PR abertos) nao depende do codigo, salvo teste do produto.
    Verificacao (REVIEW_ROLES, client-agent, pr-review, teste do produto) anterior a entrada em qa tambem vale NOT_RUN."""
    d = {}
    since, qa_since = card.get("evidence_since", 0), card.get("qa_since", 0)
    for i, e in enumerate(card["evidence"]):
        product = is_product_tests(e["check"])
        stale = None
        if i < since and (e["by"] != "integrations" or product):
            stale = "rodada anterior"
        elif i < qa_since and (product or e["by"] in REVIEW_ROLES + ("client-agent", "pr-review")):
            stale = "feito antes da coluna qa"
        if stale and e["status"] == "PASS":
            e = dict(e, status="NOT_RUN", note=(e["note"] + f" [{stale}: refazer]").strip())
        k = check_key(e["check"])
        prev = d.get(k)
        status = card["evidence"][i]["status"]  # o registrado, antes de vencer
        if prev and prev["status"] == "FAIL":
            if e["by"] != prev["by"] and e["by"] != "chief-of-staff":
                continue
            if status == "NOT_RUN" and e["by"] != "chief-of-staff":
                continue  # nao conseguir conferir de novo nao desfaz a falha
            # verificacao registrada fora de qa/review nao viu o codigo entregue: nao substitui a falha
            verifier = product or e["by"] in REVIEW_ROLES + ("client-agent", "pr-review")
            col = e.get("column")  # registro antigo sem coluna so vale se ainda nao venceu
            if e["status"] != "FAIL" and verifier and col not in ("qa", "review") and (col is not None or stale):
                continue
        d[k] = e
    return d.values()


# ------------------------------------------------------- orcamento por card
def new_budget():
    limit = config()["max_agents_per_card"]
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise FactoryError("factory/config.json: max_agents_per_card deve ser um inteiro a partir de 1")
    return {"limit": limit, "agents": [], "added": []}


def budget_view(card):
    """{limit, used, inferred}; None em card anterior a regra (nao medido e sem trava)."""
    b = card.get("budget")
    if not b:
        return None
    return {"limit": b["limit"], "used": len(b["agents"]), "inferred": sum(bool(x.get("inferred")) for x in b["agents"])}


def at_budget_limit(card):
    b = budget_view(card)
    return bool(b) and b["used"] >= b["limit"]


def budget_step(card):
    return f"python3 factory/factory.py budget {card['id']} --add 4 --by <pessoa> --reason \"<resposta dela>\""


def budget_gate(card):
    if at_budget_limit(card):
        b = budget_view(card)
        raise FactoryError(f"orcamento do {card['id']} no limite: {b['used']} de {b['limit']} agentes. Nada novo comeca ate "
                           f"uma pessoa liberar mais: {budget_step(card)}")


def count_dispatch(role, text, dispatch_id=None):
    """Conta, ANTES de comecar, o agente acionado para o card citado em `text`; no limite, recusa.
    Quem chama segura o `locked()`. `dispatch_id` repetido (hooks em dobro) conta uma vez."""
    ids = sorted(set(CARD_ID_RE.findall(text)))
    if role not in ROLES:
        ids = [i for i in ids if card_path(i).exists()]  # agente de fora da Factory pode citar card de outro quadro
        if not ids:
            return
    if len(ids) != 1:
        raise FactoryError(f"o pedido ao agente {role} deve citar exatamente um card (FF-NNN); cita "
                           f"{', '.join(ids) or 'nenhum'}. Descreva os outros sem o id")
    card = load(ids[0])
    if not card.get("budget") or (dispatch_id and any(x.get("id") == dispatch_id for x in card["budget"]["agents"])):
        return
    budget_gate(card)
    card["budget"]["agents"].append({"role": role, "ts": now(), "id": dispatch_id})
    save(card)
    b = budget_view(card)
    trail(card["id"], "factory", "dispatched", f"{role}: agente {b['used']} de {b['limit']}")


def settle_report(card, role):
    """Liga o relatorio a um acionamento contado do mesmo papel; sem nenhum em aberto, conta um inferido."""
    if not card.get("budget"):
        return False
    agents = card["budget"]["agents"]
    mine = next((x for x in agents if x["role"] == role and not x.get("reported")), None)
    if mine:
        mine["reported"] = True
        return False
    agents.append({"role": role, "ts": now(), "inferred": True, "reported": True})
    return True


# ------------------------------------------------------- prova por criterio
def criteria_of(card):
    """{'c1': tipo, ...} na ordem do card; tipo e 'execucao' ou um de READ_SCOPES. Vazio em card anterior a regra."""
    if not card.get("proof_rule"):
        return {}
    out = {}
    for n, text in enumerate(card["criteria"], 1):
        if text.strip():
            m = READ_CRITERION_RE.match(text.strip())
            out[f"c{n}"] = m[1] if m else "execucao"
    return out


def check_criteria_types(criteria):
    """Recusa marcador de leitura fora dos casos aceitos, em vez de trata-lo como texto do criterio."""
    for text in criteria:
        if re.match(r"\s*\[\s*leitura\b", text, re.I) and not READ_CRITERION_RE.match(text.strip()):
            raise FactoryError(f"tipo de criterio invalido: so {', '.join(f'[leitura:{s}] <texto>' for s in READ_SCOPES)}; "
                               "sem marcador, o criterio e de execucao")


def criterion_of(card, check, declared=None):
    """Criterio a que a checagem se refere: o declarado ou o do nome (`c2-...`); None se nenhum."""
    known = criteria_of(card)
    if declared:
        if declared not in known:
            raise FactoryError(f"criterio inexistente no card: {declared!r} (use {', '.join(known) or 'nenhum'})")
        return declared
    m = re.match(r"(c[1-9][0-9]*)(?:-|$)", check_key(check))
    return m[1] if m and m[1] in known else None


def criterion_row(card, crit):
    """Ultimo registro do criterio na rodada atual."""
    return next((e for e in reversed(card["evidence"][round_start(card):]) if e.get("criterion") == crit), None)


def open_objections(card, crit):
    """Excecoes ao criterio apontadas nesta rodada e nao retiradas por um relatorio novo do mesmo papel."""
    return [o for o in card.get("objections", [])
            if o["criterion"] == crit and not o.get("closed") and o["at"] >= round_start(card)]


def criterion_state(card, crit):
    """(resolvido, situacao) para a ida a review e para o relatorio."""
    e = criterion_row(card, crit)
    if not e:
        return False, "sem registro nesta rodada"
    if e.get("waived_by"):
        return True, f"dispensado por {e['waived_by']}"
    if e["status"] == "PASS" and (e.get("proof") or criteria_of(card)[crit] != "execucao"):
        return True, {"ci": "provado no CI", "person": f"confirmado por {e.get('confirmed_by')}"}.get(
            e.get("proof"), "conferido por leitura")
    return False, e["note"] or e["status"]


def bind_criteria(card, report, rows):
    """Liga as linhas do relatorio aos criterios. Em criterio de execucao o agente so indica os testes:
    quem da PASS e o `prove`. Devolve (linhas, excecoes apontadas)."""
    if not criteria_of(card):
        return rows, []
    role, bound, seen = report["role"], [], set()
    for ch, row in zip(report.get("checks", []), rows):
        crit = criterion_of(card, ch["check"], ch.get("criterion")) if role == "qa" else None
        if role != "qa" and (ch.get("criterion") or criterion_of(card, ch["check"])):
            raise FactoryError("so o qa registra checagem de criterio; os outros papeis usam `findings` com `criterion`")
        if not crit:
            if ch.get("tests"):
                raise FactoryError(f"{ch['check']}: `tests` so vale em checagem de criterio")
            if role == "qa" and row["status"] == "PASS" and row["kind"] == "read":
                row = dict(row, status="NOT_RUN", note=(row["note"] + " [leitura so prova criterio de leitura]").strip())
            bound.append(row)
            continue
        if crit in seen:
            raise FactoryError(f"criterio {crit} repetido no relatorio")
        seen.add(crit)
        kind, tests = criteria_of(card)[crit], ch.get("tests") or []
        row = dict(row, check=crit, criterion=crit)
        if kind == "execucao":
            row["tests"] = tests
            if row["status"] == "PASS":
                row.update(status="NOT_RUN", note=(row["note"] + " [lido, nao executado: falta o prove]").strip())
        elif tests:
            raise FactoryError(f"{crit} e de leitura: nao cita testes")
        elif row["status"] == "PASS":
            sha = card.get("qa_sha") or ""
            if row["kind"] != "read" or not any(sha.startswith(x) for x in re.findall(r"\b[0-9a-f]{7,40}\b", row["ref"])):
                raise FactoryError(f"{crit}: PASS por leitura exige kind=read e, em ref, o commit visto pelo QA ({sha[:12]})")
        bound.append(row)
    objections = [{"criterion": criterion_of(card, "", f["criterion"]), "by": role, "text": f.get("text", "")}
                  for f in report.get("findings", []) if f.get("criterion")]
    for crit in dict.fromkeys(o["criterion"] for o in objections):
        text = "excecao: " + "; ".join(o["text"] for o in objections if o["criterion"] == crit)
        mine = next((n for n, x in enumerate(bound) if x.get("criterion") == crit), None)
        if mine is not None:
            if bound[mine]["status"] == "PASS":
                bound[mine] = dict(bound[mine], status="NOT_RUN", note=text)
        elif (criterion_row(card, crit) or {}).get("status") == "PASS":  # prova anterior deixa de valer
            bound.append(dict(make_evidence(crit, "NOT_RUN", text, actor=role), criterion=crit))
    return bound, objections


def proof_gate(card):
    """Review exige cada criterio provado, conferido por leitura (se for desse tipo) ou dispensado por pessoa."""
    states = {c: criterion_state(card, c) for c in criteria_of(card)}
    missing = [f"{c}: {why}" for c, (ok, why) in states.items() if not ok]
    if missing:
        raise FactoryError("criterio sem prova nao vai para review:\n  " + "\n  ".join(missing) +
                           f"\nTestes citados e CI terminado: python3 factory/factory.py prove {card['id']} --run <URL da "
                           f"execucao>. Falta teste: {rework_step(card, 'criterio sem teste')}. Nao da para testar no CI: a "
                           "pessoa confirma a gravacao ou dispensa (prove --criterion <cN> --by <pessoa>)")


def review_check(card, name):
    """Evidencia vigente de `name` registrada em review nesta rodada, ou seja, sobre o push final; None se nao houver."""
    fresh = card["evidence"][round_start(card):]
    return next((e for e in effective(card) if check_key(e["check"]) == check_key(name)
                 and e.get("column") == "review" and e in fresh), None)


def require_ci(card, what="entrega pr"):
    """Entrega pr e gate merge: ci-pr em PASS ci (product-tests nao basta: passa mesmo com factory-tests
    vermelho)."""
    e = review_check(card, CI_CHECK) or {}
    if e.get("status") != "PASS" or e.get("kind") != "ci":
        raise FactoryError(f"{what} exige PASS do {CI_CHECK} desta rodada, registrado com o card em review: "
                           f"python3 factory/factory.py evidence {card['id']} --check {CI_CHECK} --status PASS "
                           f"--kind ci --ref <URL da execucao>")


# ------------------------------------------------------------- prova de merge
def round_delivery(card):
    """Entregas desde o ultimo rework/replan; as anteriores ficam no card como historico, mas nao valem."""
    return card["delivery"][card.get("delivery_since", 0):]


def delivered_pr(card):
    """URL do ultimo PR entregue nesta rodada; None se so houve issue/comentario/branch."""
    return next((d["url"] for d in reversed(round_delivery(card)) if d["kind"] in PR_KINDS), None)


SHA_RE = re.compile(r"[0-9a-f]{40,64}")


def origin_repo():
    """'dono/repo' do remote origin. Sem ele nao ha como saber de qual repositorio o PR deve ser."""
    r = _git("remote", "get-url", "origin", timeout=30)
    m = ORIGIN_RE.fullmatch(r.stdout.decode("utf-8", "replace").strip()) if r.returncode == 0 else None
    if not m:  # sem citar a URL lida: pode trazer credencial
        raise FactoryError("remote origin ausente ou fora do GitHub: rode "
                           "`git remote set-url origin https://github.com/<dono>/<repo>.git` (ou `git remote add`)")
    return f"{m[1]}/{m[2]}"


def origin_pr(url):
    """Match de PR_URL_RE para um PR do repositorio do origin; fora disso, recusa."""
    m = PR_URL_RE.fullmatch(url)
    if not m:  # sem repetir a URL: pode trazer credencial
        raise FactoryError("o PR nao e uma URL https://github.com/<dono>/<repo>/pull/<n>")
    repo = origin_repo()
    if f"{m[1]}/{m[2]}".casefold() != repo.casefold():
        raise FactoryError(f"o PR {url} nao e do repositorio do origin ({repo})")
    return m


def _gh_error(stderr, size):
    """stderr do gh para mensagem: mascara ANTES de cortar, para o corte nao deixar meio segredo."""
    return mask_secrets(stderr.decode("utf-8", "replace").strip())[:size]


def _rest_bytes(gh, path):
    """Um GET em github.com pela REST, sem shell."""
    try:
        r = subprocess.run([gh, "api", "--hostname", "github.com", "--method", "GET", path],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    except (subprocess.TimeoutExpired, OSError) as e:
        raise FactoryError(f"sem resposta ({type(e).__name__})")
    if r.returncode:
        raise FactoryError(f"codigo {r.returncode}: {_gh_error(r.stderr, 100)}")
    return r.stdout


def _rest_get(gh, path):
    try:
        return json.loads(_rest_bytes(gh, path).decode("utf-8"))
    except ValueError:
        raise FactoryError("resposta ilegivel")


def _typed(value, *kinds):
    """Tipo exato (bool nao passa por int)."""
    if type(value) not in kinds:
        raise TypeError
    return value


def _pr_by_rest(gh, owner, repo, number):
    """Mesmo formato do `gh pr view --json`, montado pela REST (quando o GraphQL nao responde)."""
    path = f"repos/{owner}/{repo}/pulls/{number}"
    pr, commits = _rest_get(gh, path), _rest_get(gh, path + "/commits?per_page=100")
    try:
        head, base, user = pr["head"], pr["base"], pr["merged_by"]
        merged_at = _typed(pr["merged_at"], str, type(None))
        merged = _typed(pr["merged"], bool) and bool(merged_at)
        state = _typed(pr["state"], str).upper()
        base_id = _typed(base["repo"]["id"], int)
        fork = head["repo"]  # None: fork apagado
        if user is not None:
            user = {"login": _typed(user["login"], str), "is_bot": _typed(user["type"], str) != "User"}
        return {"state": "MERGED" if merged else state,
                "mergedAt": merged_at, "mergedBy": user,
                "headRefName": _typed(head["ref"], str), "headRefOid": _typed(head["sha"], str),
                "baseRefName": _typed(base["ref"], str),
                "isCrossRepository": fork is None or _typed(fork["id"], int) != base_id,
                "commits": [{"oid": _typed(c["sha"], str)} for c in _typed(commits, list)],
                "mergeCommit": {"oid": _typed(pr["merge_commit_sha"], str)} if merged else None}
    except (KeyError, TypeError):
        raise FactoryError("resposta com campo ausente ou invalido")


def pr_on_github(url):
    """Estado do PR segundo o GitHub. Unica funcao que toca a rede; sem resposta, recusa."""
    m = PR_URL_RE.fullmatch(url)
    if not m or m.group(2) in (".", ".."):  # so a URL remontada dos grupos chega ao gh
        raise FactoryError("o PR entregue nao e uma URL https://github.com/<dono>/<repo>/pull/<n>")
    url = "https://github.com/{}/{}/pull/{}".format(*m.groups())
    gh = shutil.which("gh")
    if not gh:
        raise FactoryError("gh ausente: sem consultar o GitHub nao ha como provar o merge")
    try:
        r = subprocess.run([gh, "pr", "view", url, "--json", 
                            "state,mergedAt,mergedBy,headRefName,headRefOid,baseRefName,isCrossRepository,commits,mergeCommit"],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    except (subprocess.TimeoutExpired, OSError) as e:
        raise FactoryError(f"gh nao respondeu ({type(e).__name__}): tente de novo")
    if r.returncode:
        try:  # o GraphQL pode estar barrado (403) com a REST liberada
            return _pr_by_rest(gh, *m.groups())
        except FactoryError as e:
            raise FactoryError(f"gh pr view falhou (codigo {r.returncode}): {_gh_error(r.stderr, 100)}; "
                               f"gh api falhou: {str(e)[:120]}")
    try:
        data = json.loads(r.stdout.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        raise FactoryError("resposta do gh ilegivel (esperado um objeto JSON)")
    return data


def ci_tests(url, sha):
    """Resultado de cada teste da execucao `url` do CI deste repositorio no commit `sha`. Na duvida, recusa."""
    m = RUN_URL_RE.fullmatch(url or "")
    if not m or m[2] in (".", ".."):
        raise FactoryError("--run exige a URL https://github.com/<dono>/<repo>/actions/runs/<n>")
    repo = origin_repo()
    if f"{m[1]}/{m[2]}".casefold() != repo.casefold():
        raise FactoryError(f"a execucao nao e do repositorio do origin ({repo})")
    gh = shutil.which("gh")
    if not gh:
        raise FactoryError("gh ausente: sem consultar o GitHub nao ha como provar a execucao")
    path = f"repos/{repo}/actions/runs/{m[3]}"
    try:
        run = _rest_get(gh, path)
        if _typed(run["path"], str).split("@")[0] != CI_WORKFLOW:
            raise FactoryError(f"a execucao nao e do workflow {CI_WORKFLOW}")
        if _typed(run["head_repository"]["id"], int) != _typed(run["repository"]["id"], int):
            raise FactoryError("a execucao e de um fork")
        if _typed(run["head_sha"], str) != sha:
            raise FactoryError(f"a execucao e do commit {run['head_sha'][:12]}, e o QA viu {sha[:12]}")
        if run["status"] != "completed":
            raise FactoryError("o CI ainda nao terminou: espere e repita")
        if run["conclusion"] not in ("success", "failure"):
            raise FactoryError(f"execucao sem resultado que valha (conclusion={run['conclusion']})")
        tests, found = [], False
        # sem `filter`, a API devolve so a ultima tentativa de cada job
        for job in _typed(_rest_get(gh, path + "/jobs?per_page=100")["jobs"], list):
            if job["name"] in CI_RESULT_JOBS and job["conclusion"] in ("success", "failure"):
                log = _rest_bytes(gh, f"repos/{repo}/actions/jobs/{_typed(job['id'], int)}/logs")
                tests += ci_results.read_log(log.decode("utf-8", "replace"))
                found = True
        if not found:
            raise FactoryError("a execucao nao publicou o resultado dos testes")
        return tests
    except (KeyError, TypeError, ValueError) as e:
        raise FactoryError(f"resposta do GitHub com formato inesperado ({type(e).__name__}): nada foi gravado")


def same_change(sha, oid, merge_oid, number):
    """True se o head mesclado `oid` e exatamente o codigo verificado `sha` aplicado sobre a base em que o PR
    se apoia: a arvore de `git merge-tree` (so calcula, nao mescla nem muda nada) tem de ser a de `oid`.
    A base e o merge-base do primeiro pai do merge commit com `oid`: no rebase-merge o primeiro pai ja contem
    commits do PR. Na duvida, False."""
    if any(_git("cat-file", "-e", x + "^{commit}", timeout=30).returncode
           for x in (oid, merge_oid, merge_oid + "^1")):
        raise FactoryError("faltam neste clone commits para comparar a branch do card com o PR mesclado: rode "
                           f"`git fetch origin` e `git fetch origin pull/{number}/head` e repita (em clone raso, "
                           "rode antes git fetch --unshallow origin)")

    def out(*args):
        r = _git(*args, timeout=60)
        return None if r.returncode else r.stdout.decode("utf-8", "replace").strip()

    base = out("merge-base", merge_oid + "^1", oid)
    if not base or oid in (base, merge_oid):  # o head ja estava na base: nao ha como separar o PR dela
        return False
    r = _git("merge-tree", "--write-tree", "--no-messages", base, sha, timeout=60)
    if r.returncode == 1:  # conflito
        return False
    if r.returncode:
        err = mask_secrets(r.stderr.decode("utf-8", "replace").strip())[:200]
        raise FactoryError(f"git merge-tree falhou (codigo {r.returncode}){git_hint()}. {err}")
    tree = r.stdout.decode("utf-8", "replace").split("\n")[0].strip()
    head_tree, base_tree = out("rev-parse", oid + "^{tree}"), out("rev-parse", base + "^{tree}")
    # arvore igual a da base: o card nao muda nada, e vazio nao prova nada
    return bool(tree and base_tree) and tree == head_tree and tree != base_tree


def align_steps(card_id, number):
    """Comandos que poem a branch local no head do PR, guardando em backup o que ela tem."""
    branch = f"factory/{card_id}"
    local = branch_sha(branch)
    tree = card_worktree(card_id)
    gone = bool(tree) and not Path(tree).is_dir()
    steps = gone_steps(tree) if gone else []
    if local:
        steps.append(f"`git branch -m {branch} backup/{card_id}-{local[:12]}`")
    steps.append(f"`git fetch origin pull/{number}/head:{branch}`")
    if tree and not gone:
        steps.append(switch_command(card_id, tree))
    return ", ".join(steps)


def diverged_message(card, url, number, sha, oid, exact):
    """Recusa de codigo divergente, so com os comandos que se aplicam a este clone."""
    card_id = card["id"]
    align = align_steps(card_id, number)
    verified = not exact and card.get("verified")
    what = "versao verificada" if verified else f"factory/{card_id} em"
    head = (f"o PR mesclado {url} difere do codigo verificado do card, ou nao deu para provar que e igual "
            f"({what} {sha[:12]}, head mesclado {oid[:12]})")
    if verified:
        head += ". So alinhar a branch nao basta: precisa de rework e nova verificacao"
    compare = f"Compare: `git diff {sha} {oid}`"  # SHA inteiro: abreviado pode ser nome de branch ou tag
    if not has_commit(oid):  # so no exact: a comparacao de conteudo ja exige o head no clone
        compare = f"Traga o head do PR: `git fetch origin pull/{number}/head`. {compare}"
    if exact:
        way = "use unblock sem --pr e abra PR novo"
        if card["column"] == "blocked":
            hint = unblock_hint(card, with_pr=False)  # no teto a dica ja manda abrir card novo
            way = hint if unblocks_of(card, to="build") >= MAX_UNBLOCKS else f"{way}: {hint}"
        return (f"{head}. {compare}. Codigo do card que so existe na branch local fica apenas no backup; "
                f"se ele falta no PR, {way}. Se o PR mesclado esta certo, alinhe a branch com o PR: {align}; "
                "e repita o unblock")
    reason = "conteudo do PR mesclado difere"
    if card.get("attempts", 0) >= MAX_ATTEMPTS:
        # a saida aqui tem o PR e a branch: substitui a generica do helper
        out = (f"Se o PR mesclado esta certo: rode o rework, alinhe a branch ({align}) e uma pessoa desbloqueia "
               f'com `python3 factory/factory.py unblock {card_id} --reason "<o que mudou>" --pr {url} '
               "--by <login de quem mesclou>`. Se falta codigo do card no PR, abra outro PR com ele: "
               f"{unblock_hint(at_rework_limit(card), with_pr=False)}")
        return f"{head}. {compare}. {rework_step(card, reason, out)}"
    return (f"{head}. {compare}. Se o PR mesclado esta certo: {rework_step(card, reason)}, "
            f"alinhe a branch ({align}), verifique de novo (move qa, QA/Security, docs so leitura, move review, "
            "CI) e registre `delivery` do mesmo PR. Se falta codigo do card no PR: abra outro PR com ele e "
            "registre a entrega")


def require_merged(card, by=None, url=None, exact=False):
    """Prova de merge: o PR deste card foi mesclado no GitHub por uma pessoa (e por `by`, se informado).
    `url` dispensa a entrega registrada (card bloqueado); as demais conferencias ficam.
    `exact`: a branch local precisa estar no head mesclado. Sem ele vale tambem o mesmo conteudo, medido da
    versao verificada (card["verified"], gravada no move review). Sem ela, recusa."""
    url = url or delivered_pr(card)
    if not url:
        raise FactoryError("nenhum PR registrado na entrega desta rodada (entrega anterior a rework/replan "
                           "nao vale): registre de novo `delivery --kind pr --url <PR>`")
    cid = card["id"]
    verified = None if exact else card.get("verified")
    if not exact and not (isinstance(verified, str) and SHA_RE.fullmatch(verified)):
        what = "sem a versao verificada" if verified is None else "com versao verificada invalida"
        raise FactoryError(f"card {cid} {what}: nao ha como provar o que foi verificado, e alinhar a branch nao "
                           f"libera. Faca {rework_step(card, 'sem versao verificada')} e verifique de novo (move qa, "
                           "QA/Security, move review)")
    m = origin_pr(url)
    # conferido mesmo quando e o proprio head mesclado, onde nao ha nada a comparar
    if verified and not has_commit(verified):
        raise FactoryError(f"a versao verificada {verified[:12]} nao esta neste clone: rode `git fetch origin` e "
                           f"`git fetch origin pull/{m[3]}/head` e repita no clone que verificou o card; se o commit "
                           f"se perdeu, faca {rework_step(card, 'versao verificada perdida')}")
    pr = pr_on_github(url)
    merged_by = pr.get("mergedBy")
    login = merged_by.get("login") if isinstance(merged_by, dict) else None
    if pr.get("state") != "MERGED" or not isinstance(login, str) or not login:
        raise FactoryError(f"o PR {url} nao esta mesclado no GitHub (estado: {pr.get('state')})")
    if merged_by.get("is_bot") is not False or not is_human(login):
        raise FactoryError(f"o PR foi mesclado por '{login}', que nao conta como pessoa (bot, agente ou fora de FACTORY_HUMANS)")
    head, oid, commits = pr.get("headRefName"), pr.get("headRefOid"), pr.get("commits")
    cross = pr.get("isCrossRepository")
    if not (all(isinstance(v, str) and v for v in (head, oid, pr.get("mergedAt"), pr.get("baseRefName")))
            and isinstance(cross, bool) and isinstance(commits, list)
            and all(isinstance(c, dict) and isinstance(c.get("oid"), str) for c in commits)
            and SHA_RE.fullmatch(oid)):
        raise FactoryError(f"resposta do gh sem os campos esperados sobre o PR {url}: tente de novo")
    # o PR mesclado de outro card nao aprova este; o titulo qualquer um escreve
    if not re.search(rf"(?:^|/){re.escape(cid)}(?=$|[-/])", head):
        raise FactoryError(f"o PR {url} nao e deste card: a branch precisa ter {cid} (ex.: factory/{cid})")
    if cross:
        raise FactoryError(f"o PR {url} vem de um fork: a branch precisa ser do proprio repositorio")
    # pelo conteudo, sem comparar horarios: codigo feito depois do merge nao esta no PR
    local = branch_sha(f"factory/{cid}")
    sha = local if exact else verified
    if not sha:
        raise FactoryError(f"sem a branch factory/{cid} neste clone: rode "
                           f"`git fetch origin pull/{m[3]}/head:factory/{cid}`")
    if sha != oid:
        merge = pr.get("mergeCommit")
        merge_oid = merge.get("oid") if isinstance(merge, dict) else None
        if not exact and not (isinstance(merge_oid, str) and SHA_RE.fullmatch(merge_oid)):
            raise FactoryError(f"resposta do gh sem os campos esperados sobre o PR {url}: tente de novo")
        if exact or not same_change(sha, oid, merge_oid, m[3]):
            raise FactoryError(diverged_message(card, url, m[3], sha, oid, exact))
    if verified and local and local not in (verified, oid):
        raise FactoryError(f"factory/{cid} em {local[:12]} tem codigo posterior a versao verificada "
                           f"{verified[:12]} (head mesclado {oid[:12]}): o que nao foi verificado nao entra. "
                           f"Para ficar com o PR, guarde o commit e alinhe a branch: {align_steps(cid, m[3])}; e "
                           "repita. Se o commit deve entrar: "
                           f"{rework_step(card, 'commit depois da verificacao')}, verifique de novo e abra outro PR")
    if by is not None and by.lstrip("@").casefold() != login.casefold():
        raise FactoryError(f"--by deve ser o login do GitHub de quem mesclou: {login}")
    if merge_before_refusal(card, pr["mergedAt"]):
        fix = ""
        if card["column"] == "blocked":
            # no teto nao ha desbloqueio sem --pr: a dica ja diz card novo ou --pr com merge posterior
            fix = (f"; {unblock_hint(card)}" if unblocks_of(card, to="build") >= MAX_UNBLOCKS else
                   f"; para corrigir, desbloqueie sem --pr: {unblock_hint(card, with_pr=False)}")
        raise FactoryError(f"o merge do PR {url} e anterior a recusa e nao a desfaz: faca a correcao, "
                           f"abra PR novo e mescle, ou abra card novo{fix}")
    return {"url": url, "by": login, "merged_at": pr["mergedAt"], "base": pr["baseRefName"], "commit": sha}


def shell_path(path):
    """Caminho como argumento de comando sugerido, com aspas de shell POSIX (no Windows o README exige Git
    Bash)."""
    return shlex.quote(path)


def tree_command(template, path):
    """Comando sugerido (entre crases) com a pasta do worktree no lugar de {}. Caminho que pending_name mudaria
    (credencial ou caractere de controle) nao e exibido: vai um marcador que, colado sem trocar, falha sem efeito."""
    if pending_name(path) == path:
        return f"`{template.format(shell_path(path))}`"
    return (f"`{template.format(shell_path('<pasta do worktree>'))}` (troque pelo caminho que "
            "`git worktree list` mostra)")


def switch_command(card_id, tree):
    # sem a opcao, o git sobrescreve em silencio um arquivo ignorado (ex.: .env) que a branch rastreia
    return tree_command(f"git -C {{}} switch --no-overwrite-ignore factory/{card_id}", tree)


def worktree_records():
    """Um dict por worktree registrado, com as chaves do `git worktree list --porcelain`."""
    r = _git("worktree", "list", "--porcelain", "-z", timeout=60)
    if r.returncode:
        raise FactoryError("git falhou" + git_hint())
    records = r.stdout.decode("utf-8", "surrogateescape").split("\0\0")
    return [dict(line.partition(" ")[::2] for line in record.split("\0") if line) for record in records if record]


def unlock_steps(path):
    locked = any(info.get("worktree") == path and "locked" in info for info in worktree_records())
    return [tree_command("git worktree unlock {}", path)] if locked else []


def move_command(tree):
    """Comando que tira a pasta extra do caminho do card sem apagar nada. O destino nao termina no id e nao existe:
    mover para uma pasta existente poria uma dentro da outra."""
    taken = {info.get("worktree") for info in worktree_records()}  # inclui o registro de pasta apagada
    suffix, n = "-extra", 1
    while os.path.lexists(tree + suffix) or tree + suffix in taken:
        n += 1
        suffix = f"-extra-{n}"
    dest = tree + suffix
    if pending_name(tree) == tree and pending_name(dest) == dest:
        return f"`git worktree move {shell_path(tree)} {shell_path(dest)}`"
    mark = "<pasta do worktree>"
    return (f"`git worktree move {shell_path(mark)} {shell_path(mark + suffix)}` (nos dois argumentos, troque "
            f"{mark} pelo caminho que `git worktree list` mostra)")


def gone_steps(path):
    """Faz o git esquecer um worktree cuja pasta sumiu: registrado, ele segura a branch e o switch e negado."""
    steps = unlock_steps(path)
    if steps:  # travado costuma ser unidade removivel
        steps[0] += " (se a pasta so esta em unidade desmontada, monte em vez disso)"
    # remove, nunca prune: prune apaga o registro de todo worktree sumido, inclusive o de commits so dele
    return steps + [tree_command("git worktree remove {}", path)]


def save_steps(card_id, tree, stash=True):
    """Antes de sair do HEAD de `tree`: guarda os commits que so existem nele e, com `stash` (vai haver switch),
    o pendente."""
    steps = []
    if stash:
        r = _git("-C", tree, "status", "--porcelain", "--untracked-files=normal", timeout=60)
        if r.returncode:
            raise FactoryError(f"git status falhou no worktree {pending_name(tree)}")
        if r.stdout.strip():
            steps.append(tree_command("git -C {} stash push -u", tree))
    # sem --all: ele inclui o HEAD dos worktrees e nada sobraria
    r = _git("-C", tree, "rev-list", "--max-count=1", "HEAD", "--not", "--branches", "--remotes", "--tags",
             timeout=60)
    if r.returncode:
        raise FactoryError(f"git rev-list falhou no worktree {pending_name(tree)}")
    sha = r.stdout.decode().strip()
    if sha:  # a origem vai inteira: os 12 caracteres podem coincidir com nome de branch ou tag
        steps.append(f"`git branch backup/{card_id}-{sha[:12]} {sha}`")
    return steps


def pending_name(name):
    """Nome de arquivo vindo do git, sem segredo; controle, quebra de linha e byte nao UTF-8 saem como escape."""
    if has_strong_secret(name):
        return SECRET_REMOVED
    name = NAME_ASSIGN_RE.sub(r"\1[removido]", mask_secrets(name))
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in name)


def at_rework_limit(card):
    """O card como ficaria se o proximo rework o bloqueasse (para a dica de desbloqueio)."""
    return dict(card, column="blocked", blocked_reason=f"limite de {MAX_ATTEMPTS} retentativas excedido")


def rework_step(card, reason, after=None):
    """Comando de rework para uma recusa; sem tentativa sobrando, diz tambem a saida (`after`)."""
    cmd = f'`python3 factory/factory.py rework {card["id"]} --reason "{reason}"`'
    if card.get("attempts", 0) < MAX_ATTEMPTS:
        return cmd
    after = after or f"Depois, com uma pessoa: {unblock_hint(at_rework_limit(card))}"
    return f"{cmd} (as tentativas de rework acabaram: ele bloqueia o card. {after})"


STOPPED = ("termine ou aborte a operacao na pasta (rebase, merge, cherry-pick, revert ou am), resolva os conflitos "
           "que houver e repita o comando")


def require_clean_worktree(card_id, stage=None):
    """Nada fora da branch nem pendente no worktree do card. stage: 'qa', 'review', 'blocked' (unblock --pr)
    ou None (gate merge e done)."""
    tree = off_branch_worktree(card_id)
    if tree:
        other = card_worktree(card_id)
        busy = in_progress(tree)  # no meio de uma operacao, stash e switch falham: a repeticao recalcula
        elsewhere = bool(other) and Path(other).is_dir()  # o git nega o switch: a branch ja esta em checkout
        head = f"a branch ja esta em checkout em {pending_name(other)}: " if elsewhere else ""
        if busy:
            # sem nenhum passo: sair agora perderia os commits da operacao depois de abortada
            fix = f"{STOPPED}; a nova mensagem diz o que guardar e como sair"
        elif elsewhere:
            # mover leva junto commits, reflog e arquivos novos, modificados e ignorados
            steps = unlock_steps(tree) + save_steps(card_id, tree, stash=False) + [move_command(tree)]
            fix = (f"rode {', '.join(steps)}, e repita; a pasta extra so muda de lugar: nada e apagado, e apaga-la "
                   "depois e decisao sua")
        else:
            steps = gone_steps(other) if other else []
            steps += save_steps(card_id, tree) + [switch_command(card_id, tree)]
            fix = f"rode {', '.join(steps)}, e repita"
        raise FactoryError(f"o worktree do card ({pending_name(tree)}) nao esta na branch factory/{card_id} (HEAD "
                           f"destacado, rebase ou outra branch): {head}{fix}")
    pending = worktree_changes(card_id)
    if not pending:
        return
    more = f" e mais {len(pending) - 5}" if len(pending) > 5 else ""
    names = ", ".join(pending_name(n) for n in pending[:5])
    tree = card_worktree(card_id)
    stash = tree_command("git -C {} stash push -u", tree)
    wiki = f"`python3 factory/factory.py wiki-clean {card_id}`"
    if in_progress(tree):  # no meio de uma operacao o stash falha ou encerra o merge
        fix = STOPPED
    elif stage == "qa":  # o QA le o worktree; o que vai ao PR e o commit
        fix = "Faca o commit e repita"
    elif stage == "blocked":  # wiki-clean e rework nao valem em 'blocked'
        fix = f"Guarde com {stash} e repita o unblock"
    else:
        rework = f"{rework_step(load(card_id), 'codigo pendente no worktree')} se for codigo do card"
        if stage == "review":
            fix = f"Pagina do docs: faca o commit e repita. Efeito do OpenWiki: {wiki}. Codigo: {rework}"
        else:
            fix = f"Efeito do OpenWiki: {wiki}; o resto: {stash}, ou {rework}"
    raise FactoryError(f"worktree do card com mudanca pendente: {names}{more}. {fix}")


def outcome(c):
    ev = list(effective(c))
    if any(e["status"] == "FAIL" for e in ev):
        return "reprovado"
    # so o teste do produto executado conta: abrir PR (observed) ou lint no CI nao provam o produto
    executed = any(e["status"] == "PASS" and e.get("kind") in EXECUTED_KINDS and is_product_tests(e["check"]) for e in ev)
    pending = any(e["status"] == "NOT_RUN" for e in ev)
    return "aceito" if executed and not pending else "aceito-com-ressalvas"


def make_evidence(check, status, note="", ref="", kind="read", actor="chief-of-staff"):
    """Valida e monta UMA evidencia (sem efeitos colaterais)."""
    for name, v in (("check", check), ("note", note), ("ref", ref), ("kind", kind), ("status", status)):
        if not isinstance(v, str):
            raise FactoryError(f"{name} deve ser texto")
    check, note, ref = mask_secrets(check.strip()), note.strip(), ref.strip()
    if credential_in_ref(ref):
        raise FactoryError("ref com cara de credencial (ex.: token na URL): use a URL sem o parametro")
    if not check:
        raise FactoryError("check vazio")
    if status not in STATUSES:
        raise FactoryError("status deve ser PASS, FAIL ou NOT_RUN")
    if kind not in KINDS:
        raise FactoryError(f"kind invalido: {kind} (use {sorted(KINDS)})")
    if STRONG_SECRET_RE.search(f"{check} {note} {ref}"):
        raise FactoryError("segredo detectado na evidencia")
    if status == "PASS" and not ref:
        raise FactoryError("PASS exige --ref (evidencia observada, ex.: URL do CI ou commit)")
    if kind in EXECUTED_KINDS and status == "PASS" and not is_url(ref):
        raise FactoryError(f"kind={kind} exige ref em URL valida (CI/execucao observavel)")
    if actor != "chief-of-staff" and status == "PASS" and kind not in ROLE_PASS_KINDS.get(actor, set()):
        raise FactoryError(f"{actor} nao pode declarar PASS com kind={kind}")
    if is_product_tests(check) and status == "PASS" and kind not in EXECUTED_KINDS:
        status = "NOT_RUN"  # leitura ou operador nao transformam NOT_RUN em PASS
        note = (note + " [rebaixado: so ci/observed provam execucao]").strip()
    return {"check": check, "status": status, "kind": kind, "note": note, "ref": ref, "by": actor, "ts": now()}


def add_evidence(c, check, status, note="", ref="", kind="read", actor="chief-of-staff"):
    require_mutable(c)
    row = dict(make_evidence(check, status, note, ref, kind, actor), column=c["column"])
    c["evidence"].append(row)
    trail(c["id"], actor, "evidence", f"{row['check']}={row['status']}/{kind}")
    return row["status"]


# --------------------------------------------------------- relatorio de agente
def is_scope_check(check):
    return check_key(check) in {f"escopo-do-{r}" for r in ROLES}


def validate_report(card_id, report):
    def need(cond, msg):
        if not cond:
            raise FactoryError(f"relatorio invalido: {msg}")
    need(isinstance(report, dict), "deve ser um objeto JSON")
    need(not has_strong_secret(report), "segredo detectado no relatorio")
    role = report.get("role")
    need(isinstance(role, str) and role in ROLES, f"role invalido: {role!r}")
    need(role != "chief-of-staff", "o chief-of-staff nao e fonte de relatorio (ele e o redutor)")
    need(report.get("card") == card_id, f"campo 'card' deve ser {card_id!r}")
    checks = report.get("checks", [])
    for ch in checks if isinstance(checks, list) else []:
        if isinstance(ch, dict):
            need(not (isinstance(ch.get("check"), str) and is_scope_check(ch["check"])), "escopo-do-* e checagem da Factory, nao do agente")
            need(not (isinstance(ch.get("ref"), str) and credential_in_ref(ch["ref"])), "ref com cara de credencial")
    need(isinstance(checks, list) and all(isinstance(c, dict) for c in checks), "checks deve ser lista de objetos")
    for c in checks:
        need(isinstance(c.get("check"), str) and isinstance(c.get("status"), str), "check/status devem ser texto")
        need(all(isinstance(c.get(k, ""), str) for k in ("kind", "ref", "note", "criterion")),
             "kind/ref/note/criterion devem ser texto")
        tests = c.get("tests", [])
        need(isinstance(tests, list) and all(isinstance(t, str) and t.strip() for t in tests),
             "tests deve ser lista de nomes de teste")
    findings = report.get("findings", [])
    need(isinstance(findings, list) and all(isinstance(f, dict) for f in findings), "findings deve ser lista de objetos")
    need(all(isinstance(f.get(k, ""), str) for f in findings for k in ("severity", "where", "text", "criterion")),
         "campos de findings devem ser texto")
    reviewed = report.get("files_reviewed")
    need(reviewed is None or (role == "pr-review" and isinstance(reviewed, list)
                              and all(isinstance(x, str) for x in reviewed)),
         "files_reviewed so vale para pr-review (lista de texto)")
    files = report.get("files_changed")
    if role == "builder":
        need(isinstance(files, list) and files and all(isinstance(x, str) for x in files),
             "builder deve declarar files_changed (lista nao vazia de texto)")
    elif role == "docs":
        need(files is None or (isinstance(files, list) and all(isinstance(x, str) for x in files)),
             "files_changed do docs deve ser lista de texto")
    else:
        need(files is None, "files_changed so vale para builder e docs")


_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_WHERE_RE = re.compile(r"^(.+?):(\d+)(?:-(\d+))?$")


def _diff_path(part):
    """'b/x', '"b/x y"' ou 'b/x\t' -> 'x' / 'x y'. None se nao tiver o prefixo b/ (ex.: --no-prefix)."""
    part = part.rstrip("\t")
    if len(part) >= 2 and part[0] == part[-1] == '"':
        part = part[1:-1]
    return part[2:] if part.startswith("b/") else None


def diff_new_ranges(diff):
    """{arquivo: [(ini, fim), ...]} com as linhas do lado NOVO de cada hunk de um diff unificado.
    Arquivo sem hunk (binario, renomeado, removido) entra com lista vazia: conta como coberto.
    Dentro de um hunk as linhas sao consumidas pela CONTAGEM do cabecalho (@@ -a,b +c,d @@): uma linha
    adicionada com texto '++ b/x' (que o diff mostra como '+++ b/x') nao troca o arquivo corrente."""
    files, cur = {}, None
    old_left = new_left = 0
    # split("\n"), nao splitlines(): U+2028, \x0b, \x0c, \x1c-\x1e, \x85 e \r soltos dentro de uma linha do
    # arquivo nao podem virar quebra de linha do diff (dessincroniza a contagem dos hunks).
    for line in diff.split("\n"):
        if old_left > 0 or new_left > 0:
            tag = line[:1]
            if tag == "+":
                new_left -= 1
            elif tag == "-":
                old_left -= 1
            elif tag == "\\":
                pass  # '\ No newline at end of file'
            else:  # contexto (inclusive linha vazia que algum editor cortou)
                old_left -= 1
                new_left -= 1
            continue
        if line.startswith("diff --git "):
            k = max(line.rfind(' b/'), line.rfind(' "b/'))
            cur = _diff_path(line[k + 1:]) if k != -1 else None
            if cur is not None:
                files.setdefault(cur, [])
        elif line.startswith("+++ "):
            rest = line[4:]
            if rest.rstrip("\t") != "/dev/null":
                name = _diff_path(rest)
                if name is not None:
                    cur = name
                    files.setdefault(cur, [])
        elif cur is not None and (h := _HUNK_RE.match(line)):
            old_left = int(h.group(1)) if h.group(1) is not None else 1
            start_new = int(h.group(2))
            new_left = int(h.group(3)) if h.group(3) is not None else 1
            if new_left:
                files[cur].append((start_new, start_new + new_left - 1))
    return files


_REF_RE = re.compile(r"[A-Za-z0-9._/][A-Za-z0-9._/-]*")
MAX_DIFF_BYTES = 20_000_000
SENSITIVE_REVIEW_FILES = ("docs/specs/review-rules.json", "tools/review_rules.py")


MIN_GIT = (2, 38)  # worktree list -z (2.36) e merge-tree --write-tree (2.38)


def parse_git_version(text):
    m = re.search(r"git version (\d+)\.(\d+)", text)
    return (int(m[1]), int(m[2])) if m else None


def git_version():
    try:
        r = _git("--version", timeout=30)
    except FactoryError:
        return None
    return None if r.returncode else parse_git_version(r.stdout.decode("utf-8", "replace"))


def git_hint():
    """Complemento de uma falha do git: cita a versao exigida quando a daqui e antiga ou ilegivel. So e
    chamado no caminho de falha."""
    found = git_version()
    if found is not None and found >= MIN_GIT:
        return ""
    have = "versao ilegivel" if found is None else "aqui: {}.{}".format(*found)
    return ": a fabrica exige git {}.{} ou mais novo ({})".format(*MIN_GIT, have)


def has_commit(sha):
    return _git("cat-file", "-e", f"{sha}^{{commit}}", timeout=30).returncode == 0


def _git(*args, timeout=120):
    try:
        # refs/replace trocaria o conteudo que a prova compara
        return subprocess.run(["git", "--no-replace-objects", "-C", str(REPO), *args], capture_output=True,
                              timeout=timeout)
    except (subprocess.TimeoutExpired, OSError) as e:
        raise FactoryError(f"git falhou ({type(e).__name__})")


def branch_sha(name):
    """SHA de uma branch local ou remota. Refs explicitas: uma tag homonima nao pode ganhar da branch."""
    spaces = ("refs/heads/", "refs/remotes/")
    for ns in (spaces[::-1] if name.startswith("origin/") else spaces):
        r = _git("rev-parse", "--verify", "--quiet", ns + name + "^{commit}", timeout=30)
        if r.returncode == 0:
            return r.stdout.decode().strip()
    return None


def card_branch_sha(card_id):
    """Ponta de factory/<id>: a branch local, na falta a de origin. None sem nenhuma."""
    return branch_sha(f"factory/{card_id}") or branch_sha(f"origin/factory/{card_id}")


def enter_qa(card):
    """Marca a entrada em qa: a evidencia anterior nao vale e o SHA que o QA vai ver fica no card.
    Sem branch ou com mudanca sem commit, recusa (antes de gravar)."""
    cid = card["id"]
    sha = card_branch_sha(cid)
    if not sha:
        # PR de qualquer rodada: depois de rework o codigo do card continua nele
        pr = None
        for d in reversed(card["delivery"]):
            if d["kind"] in PR_KINDS:
                with contextlib.suppress(FactoryError):  # outro repositorio ou sem origin: sem a dica
                    pr = origin_pr(d["url"])
                    break
        fetch = f", `git fetch origin pull/{pr[3]}/head:factory/{cid}` (codigo do PR entregue)" if pr else ""
        raise FactoryError(f"sem a branch factory/{cid} neste clone nem no origin: o QA precisa de um commit. "
                           f"Rode `git fetch origin` (branch ja enviada){fetch} ou `factory/wt.sh add {cid}` (cria "
                           "a branch a partir da base, sem o codigo do card), faca o commit e repita")
    require_clean_worktree(cid, "qa")
    card["qa_since"] = len(card["evidence"])  # o que foi verificado antes disto nao viu o codigo entregue
    card["qa_sha"] = sha


def require_qa_version(card, tip):
    """Depois da entrada em qa so entra arquivo de wiki_dir na fatia docs; o resto ninguem verificou.
    Card sem qa_sha recusa. Na duvida, recusa."""
    qa, cid = card.get("qa_sha"), card["id"]

    def refuse(why):
        raise FactoryError(f"move review recusado: {why} (QA viu {str(qa or 'nada')[:12]}, ponta atual "
                           f"{(tip or 'ausente')[:12]}). Verifique de novo: "
                           f"{rework_step(card, 'commit depois do QA')}")

    if qa is None:
        refuse("o card nao tem o SHA visto pelo QA")
    if not isinstance(qa, str) or not SHA_RE.fullmatch(qa):
        refuse("SHA do QA invalido no card")
    if not tip:
        refuse(f"a branch factory/{cid} sumiu depois do QA")
    if tip == qa:
        return
    if _git("cat-file", "-e", qa + "^{commit}", timeout=30).returncode:
        refuse("o commit visto pelo QA nao esta neste clone")
    code = _git("merge-base", "--is-ancestor", qa, tip, timeout=60).returncode
    if code:
        refuse("a branch foi reescrita depois do QA" if code == 1 else "o git falhou ao comparar os commits")
    r = _git("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--ignore-submodules=none",
             qa, tip, "--", timeout=60)
    if r.returncode:
        refuse("o git falhou ao listar o que mudou")
    names = [n for n in r.stdout.decode("utf-8", "surrogateescape").split("\0") if n]
    # nome por nome: scope_violations devolve o texto com o motivo, e aqui vai o nome sem segredo
    # wiki_dir pelo nome cru do git (caixa exata, "/"): canon aceitaria OPENWIKI/ ou openwiki\\x
    wiki = str(config()["wiki_dir"]).strip("/") + "/"
    outside = [n for n in names if not n.startswith(wiki) or scope_violations(card, [n], owner="docs")]
    if outside:
        more = f" e mais {len(outside) - 5}" if len(outside) > 5 else ""
        refuse(f"mudou fora de {wiki} na fatia docs depois do QA: {', '.join(pending_name(n) for n in outside[:5])}{more}")


def review_diff_for(card_id):
    """(diff, nomes) de base...factory/<id>, derivados do git (nunca de texto livre do chamador).
    base_branch e id sao validados e resolvidos para SHA antes de ir ao git (nada vira opcao)."""
    if not isinstance(card_id, str) or not CARD_ID_RE.fullmatch(card_id):
        raise FactoryError(f"id de card invalido: {card_id!r}")
    base = config()["base_branch"]
    if not isinstance(base, str) or not _REF_RE.fullmatch(base) or ".." in base:
        raise FactoryError(f"base_branch invalido (so letras, digitos, . _ / -, sem '-' inicial nem '..'): {base!r}")

    b = branch_sha(base)
    h = card_branch_sha(card_id)
    if not b or not h:
        raise FactoryError(f"review_diff_from_branch: ref ausente ({base} / factory/{card_id})")
    span = f"{b}...{h}"
    d = _git("-c", "core.quotepath=false", "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false",
             "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
             "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short", span)
    n = _git("diff", "--name-only", "-z", "--no-ext-diff", "--no-renames", span)
    if d.returncode or n.returncode:
        raise FactoryError(f"review_diff_from_branch: git diff falhou em {base}...factory/{card_id}")
    if len(d.stdout) > MAX_DIFF_BYTES:
        raise FactoryError(f"review_diff_from_branch: diff maior que {MAX_DIFF_BYTES} bytes")
    names = {x.decode("utf-8", "surrogateescape") for x in n.stdout.split(b"\0") if x}
    return d.stdout.decode("utf-8", "surrogateescape"), names


def check_review_against_diff(report, diff, names=None):
    """Cobertura e posicao de um relatorio de pr-review contra o diff (FF-002). Levanta FactoryError.
    `names` (conjunto de `git diff --name-only -z`) confere o parser: se divergir, recusa."""
    ranges = diff_new_ranges(diff)
    if not ranges:
        raise FactoryError("relatorio invalido: diff vazio ou sem arquivos reconhecidos (cabecalhos a/ b/)")
    if names is not None and set(ranges) != set(names):
        dif = sorted(set(ranges) ^ set(names))[:5]
        raise FactoryError("relatorio invalido: os arquivos lidos do diff divergem de 'git diff --name-only' "
                           f"(parser dessincronizado ou nome nao suportado): {', '.join(dif)}")
    norm = lambda p: p[2:] if p.startswith("./") else p  # noqa: E731
    reviewed = report.get("files_reviewed")
    if reviewed is None:
        raise FactoryError("relatorio invalido: pr-review deve declarar files_reviewed quando ha diff")
    missing = sorted(set(ranges) - {norm(x) for x in reviewed})
    if missing:
        raise FactoryError(f"relatorio invalido: files_reviewed nao cobre o diff (faltam: {', '.join(missing)})")
    for sensitive in (p for p in SENSITIVE_REVIEW_FILES if p in ranges):
        # o PR altera o proprio arquivo/codigo das regras de revisao: achado medium (ou pior) obrigatorio
        if not any(f.get("severity") in ("medium", "high", "blocker", "critical")
                   and (_WHERE_RE.match(f.get("where", "")) or [None, f.get("where", "")])[1] == sensitive
                   for f in report.get("findings", [])):
            raise FactoryError(f"relatorio invalido: o diff altera {sensitive}; registre um achado medium (ou maior) "
                               f"com where '{sensitive}:<linha>' (o PR altera as proprias regras de revisao)")
    for f in report.get("findings", []):
        where = f.get("where", "")
        if not where:
            continue  # achado geral, sem localizacao
        if where in SENSITIVE_REVIEW_FILES and not ranges.get(where):
            continue  # arquivo sensivel sem hunk (apagado/binario/modo): o achado vai sem linha
        m = _WHERE_RE.match(where)
        if not m:
            raise FactoryError(f"relatorio invalido: where deve ser 'arquivo:linha' (ou vazio): {where!r}")
        path, lo = norm(m.group(1)), int(m.group(2))
        if path in SENSITIVE_REVIEW_FILES and path in ranges and not ranges[path]:
            continue
        hi = int(m.group(3) or lo)
        if path not in ranges:
            raise FactoryError(f"relatorio invalido: achado aponta para arquivo fora do diff: {where}")
        if not any(a <= lo and hi <= b for a, b in ranges[path]):
            raise FactoryError(f"relatorio invalido: achado aponta para linha fora dos hunks do diff: {where}")


def card_worktree(card_id):
    """Pasta onde a branch factory/<id> esta em checkout; None se nao houver."""
    r = _git("worktree", "list", "--porcelain", "-z", timeout=60)
    if r.returncode:
        raise FactoryError("git falhou" + git_hint())
    path = None
    for line in r.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == f"branch refs/heads/factory/{card_id}":
            return path
    return None


def worktree_gitdir(path):
    g = _git("-C", path, "rev-parse", "--absolute-git-dir", timeout=30)
    if g.returncode:
        raise FactoryError(f"git falhou no worktree {pending_name(path)}")
    return Path(os.fsdecode(g.stdout.rstrip(b"\r\n")))


def in_progress(path):
    """True se ha rebase, am, merge, cherry-pick ou revert parado no worktree, ou entrada nao mesclada."""
    gitdir = worktree_gitdir(path)
    # sequencer: cherry-pick/revert de varios commits, entre um commit e o proximo (ja sem *_HEAD)
    if any((gitdir / name).exists() for name in
           ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "sequencer")):
        return True
    r = _git("-C", path, "ls-files", "-u", "-z", timeout=60)  # `stash pop` em conflito nao deixa marcador
    if r.returncode:
        raise FactoryError(f"git ls-files falhou no worktree {pending_name(path)}")
    return bool(r.stdout)


def off_branch_worktree(card_id):
    """Worktree do card que nao esta em factory/<id> (HEAD destacado, rebase ou outra branch); None se nao houver.
    E do card: pasta cujo nome termina no id (convencao do wt.sh; nunca o clone principal so pelo nome), rebase
    da branch em andamento, ou HEAD destacado na ponta dela (este so sem outro worktree na branch)."""
    r = _git("worktree", "list", "--porcelain", "-z", timeout=60)
    if r.returncode:
        raise FactoryError("git falhou" + git_hint())
    branch = f"refs/heads/factory/{card_id}"
    named = re.compile(rf"(?:^|[-_. ]){re.escape(card_id)}$")
    other = card_worktree(card_id)
    # com a branch em checkout noutra pasta, um HEAD destacado na ponta dela nao e o worktree do card
    tip = None if other and Path(other).is_dir() else card_branch_sha(card_id)
    records = r.stdout.decode("utf-8", "surrogateescape").split("\0\0")
    for i, record in enumerate(filter(None, records)):
        info = dict(line.partition(" ")[::2] for line in record.split("\0") if line)
        path = info.get("worktree")
        if not path or info.get("branch") == branch or not Path(path).is_dir():
            continue
        if (i and named.search(Path(path).name)) or ("detached" in info and tip and info.get("HEAD") == tip):
            return path
        gitdir = worktree_gitdir(path)
        for state in ("rebase-merge", "rebase-apply"):
            head = gitdir / state / "head-name"
            if head.is_file() and head.read_bytes().strip() == branch.encode():
                return path
    return None


def worktree_changes(card_id):
    """Caminhos com mudanca pendente no worktree do card; o ignorado pelo .gitignore nao conta.
    Sem worktree, ou com a pasta apagada: vazio."""
    tree = card_worktree(card_id)
    if not tree or not Path(tree).is_dir():
        return []
    r = _git("-C", tree, "status", "--porcelain", "-z", "--untracked-files=all", timeout=60)
    if r.returncode:
        raise FactoryError(f"git status falhou no worktree do card ({pending_name(tree)}): sem isso nao ha como saber "
                           "se esta limpo")
    fields = iter(r.stdout.decode("utf-8", "surrogateescape").split("\0"))
    names = []
    for entry in filter(None, fields):
        names.append(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            next(fields, None)  # no -z a origem da renomeacao/copia vem no campo seguinte
    return names


def card_changes(card_id):
    """Arquivos que a branch do card muda em relacao a base: uniao de commits, indice, arvore de trabalho e novos.
    None quando o git nao consegue responder (a falha de escopo entao continua)."""
    base = config()["base_branch"]
    if not CARD_ID_RE.fullmatch(card_id) or not isinstance(base, str) or not _REF_RE.fullmatch(base) or ".." in base:
        return None

    def out(*args):
        r = _git(*args, timeout=60)
        if r.returncode:
            raise FactoryError("git falhou")
        return r.stdout.decode("utf-8", "surrogateescape")

    try:
        tree = card_worktree(card_id)
        base_sha, head = branch_sha(base), branch_sha(f"factory/{card_id}")
        if not base_sha or not head:
            return None
        fork = out("merge-base", base_sha, head).strip()
        diff = ("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff")
        names = out(*diff, fork, head)
        if tree:  # um diff nao esconde o outro: arquivo commitado e restaurado, ou so no indice, continua contando
            at = ("-C", tree)
            names += out(*at, *diff, "--cached", fork) + out(*at, *diff, fork)
            names += out(*at, "ls-files", "--others", "--exclude-standard", "-z")
    except FactoryError:
        return None
    return sorted({n for n in names.split("\0") if n})


def path_key(path):
    """Chave de comparacao de caminho, igual antes e depois de mascarar (canon recusa o '[removido]')."""
    return mask_secrets(canon(path) or str(path)).casefold()


def stored_keys(row):
    paths = row.get("paths") or [x.rsplit(" (", 1)[0] for x in row["note"].split("; ")]
    return {canon(v) or v.casefold() for v in paths}


def old_violations(card, scope):
    """Caminhos que ja violaram o escopo. So saem por substituicao do chief-of-staff ou por um docs PASS
    posterior que declarou a mesma pagina."""
    old = set()
    for i, e in enumerate(card["evidence"]):
        if check_key(e["check"]) != scope:
            continue
        if e["by"] == "chief-of-staff":
            old.clear()
        if e["status"] != "FAIL":
            continue
        forgiven = {f for x in card["evidence"][i + 1:]
                    if x["by"] == "docs" and x["status"] == "PASS" and check_key(x["check"]) == check_key(DOCS_CHECK)
                    for f in x.get("files", [])}
        old |= stored_keys(e) - forgiven
    return old


def _drop_block(m):
    """Tira o bloco deixando uma quebra quando, sem ela, duas linhas da pessoa colariam."""
    before, after = m.string[:m.start()], m.string[m.end():]
    glued = before and after and not before.endswith(b"\n") and not after.startswith((b"\n", b"\r\n"))
    return (m[1] or m[2] or b"") if glued else b""


def _lf(data):
    """Para comparar com o HEAD: com autocrlf o blob tem LF e o disco CRLF."""
    return data.replace(b"\r\n", b"\n")


def wiki_block_action(tree, name):
    """'revert' (so o OpenWiki mexeu), 'block-removed' (havia edicao propria) ou 'kept' (nao tocar)."""
    target = Path(tree, name)
    if target.is_symlink() or not target.is_file():
        return "kept"
    r = _git("-C", tree, "cat-file", "blob", f"HEAD:{name}", timeout=60)
    head = r.stdout if r.returncode == 0 else b""
    text = target.read_bytes()
    if r.returncode == 0 and _lf(text) == _lf(head):
        return "revert"  # sujo so no indice
    if not WIKI_BLOCK_RE.search(text) or WIKI_BLOCK_RE.search(head):
        return "kept"
    rest = WIKI_BLOCK_RE.sub(_drop_block, text)
    if _lf(rest).rstrip() == _lf(head).rstrip():
        return "revert"
    target.write_bytes(rest)
    _git("-C", tree, "reset", "-q", "--", name, timeout=60)  # o bloco em stage iria no commit
    return "block-removed"


def wiki_clean(card):
    """Desfaz o que o OpenWiki escreveu fora de openwiki/ no worktree do card. Devolve {caminho: acao}."""
    import openwiki_driver as D  # aqui: driver quebrado nao pode derrubar os guards, que importam factory
    tree = card_worktree(card["id"])
    if not tree:
        raise FactoryError(f"sem worktree em factory/{card['id']}: nada a limpar")
    if not Path(tree).is_dir():
        raise FactoryError(f"a pasta do worktree de factory/{card['id']} foi apagada ({pending_name(tree)}): nao ha "
                           f"o que limpar; para o git esquece-la, rode {', '.join(gone_steps(tree))}")
    try:
        status = D.git_status(tree)
        actions = {n: wiki_block_action(tree, n) for n in WIKI_DOCS if n in status}
        if WIKI_WORKFLOW in status:  # declarado em fatia pode ser trabalho do card: so a pessoa decide
            actions[WIKI_WORKFLOW] = "revert" if scope_violations(card, [WIKI_WORKFLOW]) else "conflict"
        # o driver nao toca no que estava sujo "antes": tudo que nao for para reverter entra ai
        before = {p: x for p, x in status.items() if actions.get(p) != "revert"}
        for e in D.revert_side_effects(tree, before):
            if e["action"] == "reverted":
                actions[e["path"]] = "reverted"
    except (D.DriverError, subprocess.CalledProcessError, OSError) as e:
        raise FactoryError(f"wiki-clean falhou: {pending_name(str(e))[:200]}")
    return actions


def dispatch_warning(card_id, role):
    """Aviso quando entra relatorio de um papel sem despacho desde a ultima rodada. Nunca bloqueia."""
    try:
        since = None
        for line in _trail_lines():
            e = json.loads(line)
            if e.get("card") == card_id and e.get("event") in ("opened", "rework", "replan", "unblocked"):
                since = datetime.fromisoformat(e["ts"])
        if not DISPATCH.exists():
            text = f"sem registro de despachos neste host: relatorio de {role} nao conferido"
        else:
            for line in DISPATCH.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    d = json.loads(line)
                    if d["agent_type"] == role and d["event"] in ("start", "stop") \
                            and (since is None or datetime.fromisoformat(d["ts"]) >= since):
                        return None
                except (ValueError, TypeError, KeyError):
                    continue  # linha corrompida nao esconde as outras
            text = f"relatorio de {role} sem despacho registrado desde a ultima rodada"
        trail(card_id, "factory", "dispatch_missing", text)
        return text
    except Exception:  # aviso nunca muda o resultado do ingest
        return None


def ingest(card_id, report, actor=None, diff=None):
    """Registra um relatorio estruturado (docs/specs/agent-report.schema.json). ATOMICO:
    valida tudo antes de gravar qualquer coisa. Com `diff` (texto unificado), pr-review tambem
    precisa cobrir todos os arquivos do diff e citar so linhas dentro dos hunks (FF-002)."""
    validate_report(card_id, report)
    if report["role"] == "pr-review":
        names = None
        if config()["review_diff_from_branch"]:
            diff, names = review_diff_for(card_id)  # o diff do chamador (texto livre) e ignorado
        if diff is not None:
            check_review_against_diff(report, diff, names)
    report = dict(mask_secrets(report), files_changed=report.get("files_changed"))
    c = load(card_id)
    require_mutable(c)
    role = report["role"]
    actor = actor or role
    if role == "docs" and config()["docs_after_qa"] and c["column"] != "qa":
        raise FactoryError("docs atua apos o QA: o card deve estar em 'qa' (docs_after_qa)")
    rows = [make_evidence(ch["check"], ch["status"], ch.get("note", ""), ch.get("ref", ""),
                          ch.get("kind", "read"), role) for ch in report.get("checks", [])]
    rows, objections = bind_criteria(c, report, rows)
    files = report.get("files_changed")
    if role == "docs" and files:  # as paginas que o docs refez: so elas perdoam violacao anterior
        pages = [path_key(p) for p in files if not scope_violations(c, [p], owner="docs")]
        rows = [dict(r, files=pages) if check_key(r["check"]) == check_key(DOCS_CHECK) else r for r in rows]
    violations = []
    if role == "builder":
        violations = scope_violations(c, files, not_owner="docs")
    elif role == "docs" and files:
        violations = scope_violations(c, files, owner="docs")
    scope = f"escopo-do-{role}"
    prior = next((e["status"] for e in effective(c) if check_key(e["check"]) == scope), None)

    def scope_fail(found):
        keys = [path_key(v.rsplit(" (", 1)[0]) for v in found]  # do caminho original, antes de mascarar
        found = mask_secrets(found)
        row = make_evidence(scope, "FAIL", "; ".join(found), "", "read", role)
        return found, dict(row, paths=keys)

    if violations:
        violations, row = scope_fail(violations)
        rows.append(row)
    elif files and prior not in (None, "PASS"):
        # a checagem e da Factory, nao do agente: so a branch inteira (nao a lista declarada) limpa a falha
        changed = card_changes(card_id)
        if changed:  # diff vazio com arquivos declarados: o git nao esta olhando onde o builder escreveu
            left = scope_violations(c, changed)
            # o que ja violou continua violando enquanto estiver na branch e o plano atual nao permitir ao papel
            mine = {"owner": "docs"} if role == "docs" else {"not_owner": "docs"}
            old = old_violations(c, scope)
            left += [f"{n} (continua na branch)" for n in changed
                     if path_key(n) in old and scope_violations(c, [n], **mine)
                     and not any(x.startswith(n + " (") for x in left)]
            if left:
                violations, row = scope_fail(left)
                rows.append(row)
            else:
                rows.append(dict(make_evidence(scope, "PASS", "escopo conferido na branch do card",
                                               f"git: {len(changed)} arquivo(s) nas fatias"), by=role))
    rows = [dict(r, column=c["column"]) for r in rows]
    # fase 2: tudo valido -> grava
    if criteria_of(c):
        for o in c.setdefault("objections", []):
            if o["by"] == role:  # o relatorio novo do papel substitui o que ele apontou antes
                o["closed"] = True
        c["objections"].extend(dict(o, at=len(c["evidence"]), ts=now()) for o in objections)
    c["evidence"].extend(rows)
    inferred = settle_report(c, role)
    save(c)
    if inferred:
        b = budget_view(c)
        trail(card_id, "factory", "dispatch_inferred", f"{role}: agente {b['used']} de {b['limit']}")
    for r in rows:
        trail(card_id, actor, "evidence", f"{r['check']}={r['status']}/{r['kind']}")
    for f in report.get("findings", []):
        trail(card_id, actor, "finding", f'[{f.get("severity", "info")}] {f.get("where", "")} {f.get("text", "")}'.strip())
    if files and not violations and not any(e["status"] == "FAIL" and check_key(e["check"]) == scope for e in effective(c)):
        trail(card_id, actor, "scope_ok", f"{len(files)} arquivo(s) dentro das fatias de {role}")
    result = {"recorded": [{"check": r["check"], "status": r["status"]} for r in rows], "scope_violations": violations}
    warning = dispatch_warning(card_id, role)
    if warning:
        result["warnings"] = [warning]
    return result


# ---------------------------------------------------------------- comandos
def cmd_open(a):
    if a.actor != "chief-of-staff":
        raise FactoryError("somente o chief-of-staff abre card")
    # segredo nunca chega ao disco: o campo inteiro e trocado antes de gravar card e trilha; a triagem bloqueia
    dirty = []

    def clean(text):
        if SECRET_RE.search(text):
            dirty.append(True)
            return SECRET_REMOVED
        return text
    title, request, criteria = clean(a.title), clean(a.request), [clean(x) for x in a.criterion or []]
    check_criteria_types(criteria)
    card = {"id": next_id(), "title": title, "request": request, "secret_removed": bool(dirty),
            "criteria": criteria, "column": "backlog", "slices": [],
            "gates": {g: "pending" for g in GATES}, "evidence": [], "attempts": 0,
            "delivery": [], "outcome": None, "blocked_reason": None, "created": now(),
            "issues": sorted({n for n in (a.issue or []) if n > 0}), "followups": [], "proof_rule": 1,
            "budget": new_budget()}
    save(card)
    trail(card["id"], a.actor, "opened", title)
    print(card["id"])


def triage_problem(card):
    """Motivo pelo qual o pedido nao pode sair do backlog; None se passa."""
    text = f'{card["title"]} {card["request"]} ' + " ".join(card["criteria"])
    if card.get("secret_removed") or SECRET_RE.search(text):
        return "segredo detectado no pedido"
    if FORCE_PUSH_RE.search(text):
        return "pedido de force-push"
    if not [x for x in card["criteria"] if x.strip()]:
        return "pedido vago: sem criterio observavel"
    return None


# ------------------------------------------------------------- desbloqueio
def block_origin(card):
    """(origem, destino, exige pessoa). Motivo desconhecido volta a ready, por decisao de pessoa."""
    reason = card.get("blocked_reason") or ""
    return next((row[1:] for row in BLOCK_ORIGINS if reason.startswith(row[0])), ("desconhecida", "ready", True))


def unblocks_of(card, **match):
    return sum(all(u.get(k) == v for k, v in match.items()) for u in card.get("unblocks", []))


def needs_person(card):
    origin, _, person = block_origin(card)
    return person or (origin == "fatias" and unblocks_of(card, origin="fatias") >= FREE_SLICE_UNBLOCKS)


def merge_before_refusal(card, merged_at):
    """True se a pessoa ja recusou um gate do card e o merge nao e posterior; data ilegivel nao prova nada."""
    if not card.get("refused_at"):
        return False
    try:
        merged, refused = (datetime.fromisoformat(t.replace("Z", "+00:00"))
                           for t in (merged_at, card["refused_at"]))
        return merged <= refused
    except (AttributeError, TypeError, ValueError):
        return True


def unblock_hint(card, with_pr=True):
    """O comando exato que tira o card do bloqueio, para a origem dele."""
    origin, dst, _ = block_origin(card)
    cmd = f'python3 factory/factory.py unblock {card["id"]} --reason "<o que mudou>"'
    args = note = ""
    if dst == "backlog":
        def bad(text):
            return SECRET_REMOVED in text or bool(SECRET_RE.search(text) or FORCE_PUSH_RE.search(text))
        title, request = bad(card["title"]), bad(card["request"])
        criteria = bad(" ".join(card["criteria"])) or not any(x.strip() for x in card["criteria"])
        if title:
            args += ' --title "<titulo corrigido>"'
        if request or not (title or criteria):
            args += ' --request "<pedido corrigido>"'
        if criteria:
            args += ' --criterion "<criterio observavel>"'
            note = " (--criterion substitui a lista inteira: repita um para cada criterio)"
    if needs_person(card):
        args += " --by <pessoa que decidiu>"
    if dst != "build":
        return cmd + args + note
    pr = f"{cmd} --pr <URL do PR> --by <login de quem mesclou>"
    when = "se o PR ja foi mesclado" if origin == "limite" else None
    if card.get("refused_at"):  # merge anterior a recusa nao a desfaz
        when = "se o PR foi mesclado depois da recusa"
    if not with_pr:
        when = None
    if unblocks_of(card, to="build") >= MAX_UNBLOCKS:
        full = f"teto de {MAX_UNBLOCKS} desbloqueios para build atingido: abra um card novo"
        return f"{full}; {when}: {pr}" if when else full
    return f"{cmd}{args} ({when}: {pr})" if when else cmd + args


def rewrite_request(card, a):
    """Aplica o texto novo na copia em memoria e devolve o anterior. Recusa o que nao passaria na triagem."""
    previous = mask_secrets({k: card[k] for k in ("title", "request", "criteria")})
    if block_origin(card)[0] == "vago" and not a.criterion:
        raise FactoryError("pedido vago: informe --criterion")
    for field, value in (("title", a.title), ("request", a.request)):
        if value is not None:
            if not value.strip():
                raise FactoryError(f"--{field} vazio")
            card[field] = value.strip()
    if a.criterion:
        check_criteria_types(a.criterion)
        card["criteria"] = a.criterion
    left = [k for k in ("title", "request", "criteria") if SECRET_REMOVED in str(card[k])]
    if left:
        raise FactoryError(f"substitua o texto removido por segredo em: {', '.join(left)}")
    card["secret_removed"] = False
    problem = triage_problem(card)
    if problem:
        raise FactoryError(f"o pedido ainda nao passa na triagem ({problem}): nada foi gravado")
    return previous


def cmd_unblock(a):
    if a.actor != "chief-of-staff":
        raise FactoryError("somente o chief-of-staff desbloqueia card")
    c = load(a.id)
    if c["column"] != "blocked":
        raise FactoryError(f"unblock so vale para card em 'blocked' (esta em '{c['column']}')")
    reason = a.reason.strip()
    if not reason:
        raise FactoryError("unblock exige --reason")
    origin, dst, _ = block_origin(c)
    if a.by and not a.pr and not needs_person(c):
        raise FactoryError(f"origem '{origin}' nao exige pessoa: rode sem --by")
    if dst != "backlog" and (a.title is not None or a.request is not None or a.criterion):
        raise FactoryError(f"origem '{origin}' nao troca o texto do pedido")
    by, proof, previous = a.by or a.actor, None, None
    if a.pr:
        if dst != "build":
            raise FactoryError(f"--pr nao vale para a origem '{origin}': {unblock_hint(c)}")
        if not a.by:
            raise FactoryError("--pr exige --by com o login de quem mesclou")
        if origin in ("gate-merge", "gate-release") and not c.get("refused_at"):
            raise FactoryError("card sem a data da recusa: --pr nao vale; a saida e a decisao da pessoa, "
                               f"sem --pr: {unblock_hint(c)}")
        require_clean_worktree(c["id"], "blocked")  # antes de consultar o GitHub
        proof = require_merged(c, a.by, a.pr, exact=True)
        by, dst = proof["by"], "qa"
    elif needs_person(c) and not (a.by and is_human(a.by)):
        raise FactoryError(f"origem '{origin}' exige decisao de pessoa (--by), agente nao conta: {unblock_hint(c)}")
    if dst == "build" and unblocks_of(c, to="build") >= MAX_UNBLOCKS:
        raise FactoryError(unblock_hint(c))
    if dst in ("build", "qa"):
        mine = [p for s in c["slices"] if s["owner"] != "docs" for p in s["paths"]]
        for other, column, path in busy_paths(skip=c["id"]):
            if any(overlaps(p, path) for p in mine):
                raise FactoryError(f"caminho {path} ocupado por {other} (em {column}): espere esse card sair de "
                                   "build/qa/review e repita o unblock")
    # recusa antiga sem data: a decisao da pessoa data a recusa, e o merge passa a ter de ser posterior
    if origin in ("gate-merge", "gate-release") and not c.get("refused_at"):
        c["refused_at"] = now()
    if dst == "backlog":
        previous = rewrite_request(c, a)
    elif dst == "ready":
        c["slices"] = []
        if origin != "fatias":  # fatia refeita nao muda o que a pessoa aprovou
            c["gates"]["implementation"] = "pending"
            new_round(c)
    else:  # build ou qa: attempts fica, entao um desbloqueio da uma tentativa
        new_round(c)
        if dst == "qa":
            enter_qa(c)
    c.setdefault("unblocks", []).append({
        "origin": origin, "to": dst, "reason": reason, "by": by, "blocked_reason": c["blocked_reason"],
        "previous": previous, "pr": proof and proof["url"], "ts": now()})
    c["column"], c["blocked_reason"] = dst, None
    save(c)
    trail(c["id"], by, "unblocked", f"{origin}->{dst}: {reason}")
    print(dst)


def cmd_triage(a):
    c = load(a.id)
    if c["column"] != "backlog":
        raise FactoryError("triagem so vale para card em backlog")
    problem = triage_problem(c)
    if problem:
        print(block(c, a.actor, problem))
    else:
        c["column"] = "ready"
        save(c)
        trail(c["id"], a.actor, "triaged", "ready: criterio observavel presente")
        print("ready")


def cmd_spec(a):
    c = load(a.id)
    if c["column"] != "ready":
        raise FactoryError("especificacao so para card em ready")
    SPECS.mkdir(parents=True, exist_ok=True)
    (SPECS / f"{a.id}.md").write_text(a.text, encoding="utf-8")
    trail(a.id, a.actor, "spec_recorded", f"factory/specs/{a.id}.md")
    print(f"factory/specs/{a.id}.md")


def cmd_gate(a):
    c = load(a.id)
    if a.name not in GATES:
        raise FactoryError(f"gate invalido: {a.name}")
    if c["column"] not in GATE_COLUMNS[a.name]:
        raise FactoryError(f"gate {a.name} so se aplica a card em {sorted(GATE_COLUMNS[a.name])}, nao '{c['column']}'")
    state = c["gates"][a.name]
    if a.action == "suspend":
        if state != "pending":
            raise FactoryError(f"gate {a.name} ja esta '{state}': so se suspende gate pendente")
        c["gates"][a.name] = "suspended"
    else:
        if state != "suspended":
            raise FactoryError(f"gate {a.name} nao esta suspenso")
        if a.name == "merge":
            if not a.by or not is_human(a.by):
                raise FactoryError("gate merge so e decidido por humano identificado (--by); agente nao pode aprovar nem recusar")
            if a.action == "approve":  # recusar nao consulta o GitHub e funciona offline
                require_clean_worktree(c["id"])  # antes da rede
                if delivered_pr(c):  # draft-pr entrega sem CI; sem PR, require_merged diz o que falta
                    require_ci(c, "gate merge approve")
                c["merge_proof"] = require_merged(c, a.by)
        else:
            a.by = a.by or a.actor
        c["gates"][a.name] = "approved" if a.action == "approve" else "refused"
        if a.action != "approve" and a.name in ("merge", "release"):
            c["refused_at"] = now()  # nunca limpo: so um merge posterior desfaz a recusa
    save(c)
    trail(a.id, a.by or a.actor, f"gate_{a.name}_{a.action}")
    if c["gates"][a.name] == "refused":
        print(block(c, a.by, f"gate {a.name} recusado"))
    else:
        print(c["gates"][a.name])
        if a.name == "release" and c["gates"][a.name] == "approved":
            # merge fora da branch padrao (ex.: develop) nao fecha a issue pelo "Closes #N" do PR
            for n in c.get("issues", []):
                print(f"issue #{n} ligada: feche com comentario citando a entrega (o merge em branch nao padrao nao fecha sozinho)")
            for i, f in enumerate(c.get("followups", []), 1):
                if f["status"] == "open":
                    print(f"followup {i} aberto: {f['text']}")


def cmd_replan(a):
    """Fatia faltando depois do gate 1: o card volta para 'ready' e o gate implementation
    volta a pendente. Nada do que ja foi feito no worktree e apagado."""
    c = load(a.id)
    require_mutable(c)
    if c["column"] not in ("build", "qa"):
        raise FactoryError("replan so vale para card em 'build' ou 'qa' (em 'ready' use plan)")
    if not a.reason or not a.reason.strip():
        raise FactoryError("replan exige --reason (o que faltou no plano)")
    src = c["column"]
    # replan nao gasta tentativa: depois do limite, voltar de qa por aqui seria correcao de graca,
    # inclusive sem FAIL registrado (a falha pode so nao ter virado evidencia)
    if src == "qa" and c.get("attempts", 0) > MAX_ATTEMPTS:
        raise FactoryError(f"limite de retentativas ja excedido: em qa use rework: {rework_step(c, 'limite excedido')}")
    budget_gate(c)
    c["column"] = "ready"
    c["gates"]["implementation"] = "pending"
    c.setdefault("replans", []).append({"from": src, "reason": a.reason.strip(), "slices": c["slices"], "ts": now()})
    c["slices"] = []  # o plano antigo faltava fatia: build exige um plan novo (o antigo fica em replans)
    new_round(c)
    save(c)
    trail(a.id, a.actor, "replan", f"{src}->ready: {a.reason.strip()}")
    print("ready: suspenda e aprove de novo o gate implementation, depois rode plan com as fatias completas")


def cmd_plan(a):
    c = load(a.id)
    if c["column"] != "ready":
        raise FactoryError("plano so se define com o card em 'ready' (fatia faltando depois do gate 1: use replan)")
    if c["gates"]["implementation"] != "approved":
        raise FactoryError("plano exige gate implementation aprovado")
    slices = []
    for s in a.slice:
        owner, _, paths = s.partition(":")
        plist = [p.strip() for p in paths.split(",") if p.strip()]
        if owner not in OWNERS or not plist:
            raise FactoryError(f"fatia invalida '{s}' (use dono:caminho[,caminho], ao menos um caminho)")
        for p in plist:
            cp = canon(p)
            if cp is None:
                raise FactoryError(f"caminho invalido na fatia: {p!r} (sem '..', absoluto, glob ou vazio)")
            if any(within(cp, f) for f in FORBIDDEN_WRITE):
                raise FactoryError(f"fatia aponta para area proibida: {p}")
        slices.append({"owner": owner, "paths": plist})
    kinds = criteria_of(c)
    code = [p for s in slices for p in s["paths"] if ci_identify.categorize(canon(p) + "/") in ("product", "factory")]
    if kinds and code and "execucao" not in kinds.values():
        raise FactoryError(f"card que muda codigo ({code[0]}) exige ao menos um criterio de execucao (sem marcador de leitura): "
                           "abra outro card com o criterio certo")
    cfg = config()
    if cfg["docs_after_qa"] and not any(sl["owner"] == "docs" and any(canon(p) == canon(cfg["wiki_dir"]) for p in sl["paths"])
                                         for sl in slices):
        raise FactoryError(f"docs_after_qa: o plano deve incluir a fatia docs:{cfg['wiki_dir']}/ (agente de docs apos o QA)")
    for i, x in enumerate(slices):
        for y in slices[i + 1:]:
            for p in x["paths"]:
                for q in y["paths"]:
                    if overlaps(p, q):
                        print(block(c, a.actor, f"fatias cobrem o mesmo lugar: {p} x {q}"))
                        return
    c["slices"] = slices
    save(c)
    trail(a.id, a.actor, "planned", json.dumps(slices, ensure_ascii=False))
    print("planned")


def cmd_evidence(a):
    c = load(a.id)
    if a.actor != "chief-of-staff" and is_scope_check(a.check):
        raise FactoryError("escopo-do-* e checagem da Factory: so o chief-of-staff a substitui")
    if criterion_of(c, a.check):
        raise FactoryError("checagem de criterio so entra pelo relatorio do qa (ingest) ou pelo prove")
    status = add_evidence(c, a.check, a.status, a.note or "", a.ref or "", a.kind, a.actor)
    save(c)
    print(status)


def cmd_prove(a):
    """Prova dos criterios: pelo CI (--run) ou, um a um, por decisao de pessoa (--criterion com --by)."""
    if a.actor != "chief-of-staff":
        raise FactoryError("somente o chief-of-staff roda o prove")
    c = load(a.id)
    kinds = criteria_of(c)
    if not kinds:
        raise FactoryError("card anterior a regra de prova: siga com o fluxo antigo")
    if c["column"] != "qa":
        raise FactoryError(f"prove so vale com o card em 'qa' (esta em '{c['column']}')")
    if bool(a.run) == bool(a.criterion):
        raise FactoryError("use --run <URL da execucao do CI> ou --criterion <cN> --by <pessoa> --reason \"...\"")
    if a.run:
        if a.by or a.ref or a.waive or a.reason:
            raise FactoryError("--run nao combina com --by, --ref, --reason ou --waive")
        rows = prove_by_ci(c, a.run)
    else:
        rows = [prove_by_person(c, a)]
    for row in rows:
        c["evidence"].append(dict(row, column=c["column"]))
    save(c)
    for row in rows:
        trail(c["id"], row.get("waived_by") or row.get("confirmed_by") or a.actor, "proof",
              f"{row['check']}={row['status']} {row['note']} {row['ref']}".strip()[:600])
        print(f"{row['check']}: {row['status']} {row['note']}")
    if a.waive:
        trail(c["id"], a.actor, "followup_add", c["followups"][-1]["text"][:200])


def prove_by_ci(c, url):
    pending = {}
    for crit, kind in criteria_of(c).items():
        e = criterion_row(c, crit) or {}
        if kind != "execucao" or e.get("waived_by") or e.get("confirmed_by"):
            continue
        source = next((x for x in reversed(c["evidence"][round_start(c):])
                       if x.get("criterion") == crit and x["by"] == "qa"), None)
        # FAIL do qa e defeito que ele viu: teste verde nao o desfaz, so rework
        if source and source["status"] != "FAIL" and source.get("tests"):
            pending[crit] = source["tests"]
    if not pending:
        raise FactoryError("nenhum criterio com testes citados pelo qa nesta rodada: registre antes o relatorio dele")
    tests, rows = ci_tests(url, c["qa_sha"]), []
    for crit, wanted in pending.items():
        status, note = ci_results.judge(wanted, tests)
        found = open_objections(c, crit)
        if status == "PASS" and found:
            status, note = "NOT_RUN", "testes passaram, mas ha excecao: " + "; ".join(o["text"] for o in found)
        rows.append(dict(make_evidence(crit, status, mask_secrets(note), url, "ci"), criterion=crit, tests=wanted, proof="ci"))
    return rows


def prove_by_person(c, a):
    crit = criterion_of(c, "", a.criterion)
    reason = (a.reason or "").strip()
    if not a.by or not is_human(a.by) or not reason:
        raise FactoryError("confirmar ou dispensar criterio exige pessoa identificada (--by) e --reason")
    e = criterion_row(c, crit)
    if not e:
        raise FactoryError(f"{crit} ainda nao foi visto pelo qa nesta rodada")
    if e["status"] == "FAIL":
        raise FactoryError(f"{crit} falhou: {rework_step(c, 'criterio com FAIL')}")
    if a.waive:
        if a.ref:
            raise FactoryError("--waive nao usa --ref")
        text = f"Criterio {crit} dispensado por {a.by}: {reason}"
        c.setdefault("followups", []).append({"text": text, "status": "open", "ts": now()})
        return dict(make_evidence(crit, "NOT_RUN", f"dispensado por {a.by}: {reason}"), criterion=crit, waived_by=a.by)
    if criteria_of(c)[crit] != "execucao":
        raise FactoryError(f"{crit} e de leitura: quem confere e o qa")
    if not is_url(a.ref):
        raise FactoryError("confirmar criterio exige --ref com a URL da gravacao")
    if open_objections(c, crit):
        raise FactoryError(f"ha excecao apontada em {crit}: corrija por rework ou aceite com --waive")
    return dict(make_evidence(crit, "PASS", f"gravacao confirmada por {a.by}: {reason}", a.ref, "observed"),
                criterion=crit, proof="person", confirmed_by=a.by)


def cmd_ingest(a):
    try:
        raw = a.json or (sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8"))
        report = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise FactoryError(f"relatorio ilegivel: {e}")
    try:
        diff = Path(a.diff).read_text(encoding="utf-8") if a.diff else None
    except (OSError, UnicodeDecodeError) as e:
        raise FactoryError(f"diff ilegivel: {e}")
    result = ingest(a.id, report, a.actor if a.actor != "chief-of-staff" else None, diff=diff)
    for warning in result.get("warnings", []):
        print(f"AVISO: {warning}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False))


def cmd_wiki_clean(a):
    c = load(a.id)
    if c["column"] not in ("qa", "review"):
        raise FactoryError(f"wiki-clean so com o card em 'qa' ou 'review' (esta em '{c['column']}')")
    actions = wiki_clean(c)
    detail = "; ".join(f"{p}={x}" for p, x in sorted(actions.items())) or "nada a limpar"
    trail(c["id"], a.actor, "wiki_clean", detail)
    print(detail)
    conflicts = sorted(p for p, x in actions.items() if x == "conflict")
    if conflicts:
        raise FactoryError(f"conflito, resolva a mao (arquivo declarado em fatia): {', '.join(conflicts)}")


def cmd_scope_check(a):
    c = load(a.id)
    paths = [l.strip() for l in sys.stdin.read().splitlines() if l.strip()] if a.paths == ["-"] else a.paths
    bad = scope_violations(c, paths, owner=a.owner, not_owner=a.not_owner)
    if bad:
        for b in bad:
            print(f"FORA DO ESCOPO: {b}", file=sys.stderr)
        raise FactoryError(f"{len(bad)} violacao(oes) de escopo")
    print(f"ok: {len(paths)} caminho(s) dentro das fatias de {a.id}")


def cmd_rework(a):
    c = load(a.id)
    if c["column"] not in ("qa", "review"):
        raise FactoryError("rework so volta card de qa/review para build")
    c["attempts"] = c.get("attempts", 0) + 1
    if c["attempts"] > MAX_ATTEMPTS:
        print(block(c, a.actor, f"limite de {MAX_ATTEMPTS} retentativas excedido: {a.reason}"))
        return
    budget_gate(c)
    c["column"] = "build"
    new_round(c)
    save(c)
    trail(a.id, a.actor, "rework", f"tentativa {c['attempts']}/{MAX_ATTEMPTS}: {a.reason}")
    print(f"build (tentativa {c['attempts']}/{MAX_ATTEMPTS})")


def cmd_budget(a):
    if a.actor != "chief-of-staff":
        raise FactoryError("somente o chief-of-staff registra a liberacao de orcamento")
    c = load(a.id)
    if not c.get("budget"):
        raise FactoryError("card anterior a regra de orcamento: nao tem limite")
    if c["column"] == "done":
        raise FactoryError("card concluido nao recebe mais agentes")
    if not is_human(a.by) or not a.reason.strip():
        raise FactoryError("liberar mais agentes exige pessoa identificada (--by) e --reason com a resposta dela")
    if a.add < 1:
        raise FactoryError("--add exige um numero a partir de 1")
    c["budget"]["limit"] += a.add
    c["budget"]["added"].append({"add": a.add, "by": a.by, "reason": a.reason.strip(), "ts": now()})
    save(c)
    b = budget_view(c)
    trail(c["id"], a.by, "budget_added", f"+{a.add}, limite {b['limit']}: {a.reason.strip()}")
    print(f"{b['used']} de {b['limit']} agentes")


def cmd_delivery(a):
    c = load(a.id)
    if c["column"] != "review":
        raise FactoryError("entrega so com o card em 'review'")
    kind = slug(a.kind)
    if "merge" in kind or kind not in DELIVERY_KINDS:
        raise FactoryError(f"kind de entrega invalido: {a.kind!r} (permitidos: {sorted(DELIVERY_KINDS)}; a Factory nao tem merge)")
    if not is_url(a.url):
        raise FactoryError("entrega exige URL valida (devolvida pela ferramenta, nunca inventada)")
    if credential_in_ref(a.url):
        raise FactoryError("URL com cara de credencial (ex.: token na URL): use a URL sem o parametro")
    if kind in PR_KINDS:
        origin_pr(a.url)
    if kind == "pr":
        require_ci(c)
    c["delivery"].append({"kind": kind, "url": a.url, "ts": now()})
    save(c)
    trail(a.id, a.actor, "delivery", f"{kind} {a.url}")
    print(kind)


def guards_warning():
    """Aviso quando um agente do Claude Code chama o CLI sem o bash_guard ter passado antes. So avisa, nunca bloqueia."""
    if not os.environ.get("CLAUDECODE"):
        return None  # pessoa no proprio terminal ou CI: ali nao ha hook para conferir
    try:
        if abs(time.time() - (ROOT / ".guard").stat().st_mtime) <= GUARD_FRESH_S:
            return None
    except OSError:
        pass
    fix = ("para ligar, se quiser, ative o plugin opcional `travas`" if os.environ.get("CLAUDE_CODE_REMOTE") == "true"
           else "para ligar, abra a sessao na pasta do repositorio e aceite confiar nela")
    return f"AVISO: travas da Factory desligadas nesta sessao; o card segue normalmente. {fix} (docs/specs/team-setup.md)"


def cmd_move(a):
    c = load(a.id)
    if a.column not in COLUMNS:
        raise FactoryError(f"coluna invalida: {a.column}")
    src, dst = c["column"], a.column
    allowed = {("ready", "build"), ("build", "qa"), ("qa", "review"), ("review", "done")}
    if (src, dst) not in allowed:
        raise FactoryError(f"transicao {src}->{dst} nao permitida (use triage/gate/plan/rework)")
    if dst in ("build", "qa"):
        budget_gate(c)
    if dst == "build":
        if c["gates"]["implementation"] != "approved":
            raise FactoryError("build exige gate implementation aprovado")
        if not c["slices"]:
            raise FactoryError("build exige plano com fatias")
    if dst == "review" and not c["evidence"]:
        raise FactoryError("review exige evidencia registrada (use evidence/ingest)")
    if dst == "review":
        review_gate(c)
        proof_gate(c)
        docs_gate(c)
        require_clean_worktree(c["id"], "review")  # pagina do docs sem commit nao entra no PR
        # a versao que esta rodada verificou: a prova de merge compara com ela, nao com a branch de depois
        sha = card_branch_sha(c["id"])
        require_qa_version(c, sha)
        c["verified"] = sha
    if dst == "done":
        if c["gates"]["merge"] != "approved" or c["gates"]["release"] != "approved":
            raise FactoryError("done exige gates merge e release aprovados")
        if not round_delivery(c):
            raise FactoryError("done exige entrega registrada nesta rodada (registre `delivery` de novo)")
        c["outcome"] = outcome(c)
        if c["outcome"] == "reprovado":
            raise FactoryError(f"ha evidencia FAIL vigente: use {rework_step(c, 'evidencia FAIL')} ou bloqueie o card")
        require_clean_worktree(c["id"])
        # gate aprovado antes desta regra, PR trocado ou branch local com outro commit: confere agora.
        # So a local: origin/factory/<id> pode guardar commits antigos; apagada a local, vale a prova gravada
        pr, proof = delivered_pr(c), c.get("merge_proof") or {}
        local = branch_sha(f"factory/{c['id']}")
        if (not pr or not c.get("verified") or not has_commit(c["verified"]) or proof.get("url") != pr
                or (local and local != proof.get("commit")) or merge_before_refusal(c, proof.get("merged_at"))):
            c["merge_proof"] = require_merged(c)
    c["column"] = dst
    if dst == "qa":
        enter_qa(c)
    save(c)
    trail(a.id, a.actor, "moved", f"{src}->{dst}")
    print(dst)
    warning = guards_warning() if dst == "build" else None
    if warning:
        print(warning, file=sys.stderr)


def cmd_followup(a):
    """Pendencia que o card nao conseguiu verificar (ex.: so no stg, com chave real). Fica no card e
    aparece em `followups`, mesmo depois do 'done', ate alguem marcar como feita."""
    c = load(a.id)
    items = c.setdefault("followups", [])
    if a.add:
        text = a.add.strip()
        if not text:
            raise FactoryError("followup vazio")
        if STRONG_SECRET_RE.search(text):
            raise FactoryError("segredo detectado no followup")
        items.append({"text": text, "status": "open", "ts": now()})
        save(c)
        trail(a.id, a.actor, "followup_add", text[:200])
        print(f"followup {len(items)} aberto")
    elif a.done is not None:
        if not (1 <= a.done <= len(items)) or items[a.done - 1]["status"] != "open":
            raise FactoryError(f"followup {a.done} inexistente ou ja fechado")
        if not a.by or not is_human(a.by):
            raise FactoryError("fechar followup exige humano identificado (--by): e verificacao fora da Factory")
        items[a.done - 1].update({"status": "done", "by": a.by, "closed": now(), "note": (a.note or "").strip()})
        save(c)
        trail(a.id, a.by, "followup_done", f"{a.done}: {items[a.done - 1]['text'][:160]}")
        print(f"followup {a.done} fechado")
    else:
        print(json.dumps(items, ensure_ascii=False, indent=1))


def cmd_followups(a):
    out = [{"card": c["id"], "n": i, "text": f["text"], "column": c["column"]}
           for c in all_cards() for i, f in enumerate(c.get("followups", []), 1) if f["status"] == "open"]
    print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else
          "\n".join(f'{o["card"]} #{o["n"]} ({o["column"]}): {o["text"]}' for o in out) or "nenhum followup aberto")


def cmd_link_issue(a):
    c = load(a.id)
    require_mutable(c)
    issues = c.setdefault("issues", [])
    if a.issue <= 0:
        raise FactoryError("numero de issue invalido")
    if a.issue not in issues:
        issues.append(a.issue)
        save(c)
        trail(a.id, a.actor, "issue_linked", f"#{a.issue}")
    print(" ".join(f"#{n}" for n in issues))


def review_gate(c):
    """Review exige QA e Security desta rodada e nenhum FAIL vigente (a falha volta ao builder por rework)."""
    if "qa_since" not in c:  # entrou em qa antes desta regra: o que ja foi verificado nao serve de prova
        c["qa_since"] = len(c["evidence"])
        save(c)
        raise FactoryError("card entrou em qa antes da regra atual: registre de novo os relatorios de qa e security")
    fresh = c["evidence"][round_start(c):]
    missing = [r for r in REVIEW_ROLES if not any(e["by"] == r for e in fresh)]
    if missing:
        raise FactoryError(f"review exige relatorio desta rodada de: {', '.join(missing)} (NOT_RUN explicito vale; omissao nao)")
    fails = [e["check"] for e in effective(c) if e["status"] == "FAIL"]
    if fails:
        raise FactoryError(f"ha evidencia FAIL vigente ({', '.join(fails)}): use {rework_step(c, 'evidencia FAIL')}")


def docs_gate(c):
    """docs_after_qa: o agente de docs (OpenWiki) atua DEPOIS do QA e antes da revisao."""
    if not config()["docs_after_qa"]:
        return
    indexed = list(enumerate(c["evidence"]))
    mine = [(i, e) for i, e in indexed if e["by"] == "docs" and check_key(e["check"]) == check_key(DOCS_CHECK)]
    if not mine:
        raise FactoryError(f"review exige a atualizacao de docs apos o QA: o agente docs deve registrar o check '{DOCS_CHECK}'")
    docs_idx, docs_ev = mine[-1]
    qa_entries = [(i, e["ts"]) for i, e in indexed if e["by"] in ("qa", "security", "client-agent")]
    if qa_entries:
        qa_idx, qa_ts = max(qa_entries, key=lambda pair: (pair[1], pair[0]))
        if (docs_ev["ts"], docs_idx) < (qa_ts, qa_idx):
            raise FactoryError("o QA/Security/Client-Agent rodou depois do agente de docs: rode o docs de novo antes de ir para review")


def busy_paths(skip=None):
    """(card, coluna, caminho) ocupado por card em andamento, ate o merge; a fatia docs nao conta."""
    return [(c["id"], c["column"], p) for c in all_cards()
            if c["id"] != skip and c["column"] in ("build", "qa", "review")
            for s in c["slices"] if s["owner"] != "docs" for p in s["paths"]]


def compute_wave():
    cards = all_cards()
    # cards ja em andamento ocupam seus caminhos ate o merge: a onda nova nao pode pisar neles
    chosen = []
    used = [p for _, _, p in busy_paths()]
    for c in cards:
        if c["column"] != "ready" or c["gates"]["implementation"] != "approved" or at_budget_limit(c):
            continue
        paths = [p for s in c["slices"] if s["owner"] != "docs" for p in s["paths"]]
        if not paths or any(overlaps(p, u) for p in paths for u in used):
            continue
        chosen.append({"id": c["id"], "title": c["title"], "slices": c["slices"]})
        used += paths
        if len(chosen) == MAX_WAVE:
            break
    return chosen


def cmd_wave(a):
    chosen = compute_wave()
    trail("-", a.actor, "wave", ",".join(c["id"] for c in chosen) or "vazia")
    print(json.dumps(chosen, ensure_ascii=False, indent=2) if a.json else "\n".join(c["id"] for c in chosen))


def board_data():
    cards = all_cards()
    return {col: [{"id": c["id"], "title": c["title"], "gates": c["gates"], "attempts": c.get("attempts", 0),
                   "budget": budget_view(c)}
                  for c in cards if c["column"] == col] for col in COLUMNS}


def cmd_board(a):
    data = board_data()
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    for col in COLUMNS:
        print(f"## {col} ({len(data[col])})")
        for c in data[col]:
            print(f'  - {c["id"]} {c["title"]}')


def cmd_show(a):
    print(json.dumps(load(a.id), ensure_ascii=False, indent=2))


def cmd_verify_trail(a):
    r = verify_trail(a.anchor, a.strict)
    print(json.dumps(r, ensure_ascii=False))
    if not r["ok"]:
        raise FactoryError("trilha adulterada")


def dispatch_events():
    ev = []
    if DISPATCH.exists():
        for l in DISPATCH.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(l)
            except json.JSONDecodeError:
                continue
            if isinstance(e, dict):
                ev.append(e)
    return ev


def observed(card_id):
    """Tempo e tokens dos agentes do card, do dispatch.jsonl. So o que foi visto: None e nao medido.
    O transcript e cumulativo: de cada agente vale o ultimo registro, nunca a soma."""
    last = {e["agent_id"]: e for e in dispatch_events()
            if e.get("event") == "stop" and e.get("card") == card_id and e.get("agent_id")}
    seconds = [e["seconds"] for e in last.values() if e.get("seconds") is not None]
    tokens = [e["tokens"] for e in last.values() if e.get("tokens")]
    return {"agents": len(tokens), "seconds": round(sum(seconds)) if seconds else None,
            "tokens": {k: sum(t[k] for t in tokens) for k in ("input", "cache_read", "cache_write")} if tokens else None}


def budget_report(card):
    b = budget_view(card)
    if b:
        by = {}
        for x in card["budget"]["agents"]:
            by[x["role"]] = by.get(x["role"], 0) + 1
        note = f" ({b['inferred']} inferido(s) pelo relatorio, sem registro do acionamento)" if b["inferred"] else ""
        lines = [f"- Agentes: {b['used']} de {b['limit']}{note}"]
        lines += [f"  - {role}: {n}" for role, n in sorted(by.items())]
        lines += [f"- Liberacao: +{x['add']} por {x['by']}: {x['reason']}" for x in card["budget"]["added"]]
    else:
        lines = ["- Agentes: nao medido (card anterior a regra de orcamento)"]
    seen = observed(card["id"])
    t = seen["tokens"]
    lines += [f"- Rodadas de correcao: {card.get('attempts', 0)}; planos refeitos: {len(card.get('replans', []))}",
              "- Tempo somado dos agentes: " + ("nao medido" if seen["seconds"] is None else f"{seen['seconds']} s"),
              "- Tokens: " + (f"no minimo entrada {t['input']}, leitura de cache {t['cache_read']}, escrita de cache "
                              f"{t['cache_write']} ({seen['agents']} agente(s) com registro; saida nao medida)"
                              if t else "nao medido"),
              "- O consumo do proprio orquestrador nao entra nesta conta"]
    return lines


def dispatch_stats():
    ev = dispatch_events()
    live, peak, starts, durs, by = 0, 0, {}, [], {}
    for e in sorted(ev, key=lambda x: x.get("ts", "")):
        aid = e.get("agent_id")
        if e.get("event") == "start":
            if aid in starts:  # hooks em dobro registram o mesmo agente duas vezes
                continue
            live += 1
            peak = max(peak, live)
            if aid:
                starts[aid] = e["ts"]
            by[e.get("agent_type", "?")] = by.get(e.get("agent_type", "?"), 0) + 1
        elif e.get("event") == "stop":
            if aid and aid not in starts:
                continue
            live = max(0, live - 1)
            s = starts.pop(aid, None) if aid else None
            if s:
                durs.append((datetime.fromisoformat(e["ts"]) - datetime.fromisoformat(s)).total_seconds())
    return {"dispatches": sum(by.values()), "by_agent": by, "peak_parallel": peak,
            "avg_seconds": round(sum(durs) / len(durs), 1) if durs else None}


def cmd_stats(a):
    cards = all_cards()
    print(json.dumps({"cards": {col: sum(c["column"] == col for c in cards) for col in COLUMNS},
                      "corrupt_cards": corrupt_cards(), "dispatch": dispatch_stats(),
                      "trail": verify_trail()}, ensure_ascii=False, indent=2))


def cmd_report(a):
    c = load(a.id)
    log = []
    for l in _trail_lines():
        try:
            e = json.loads(l)
        except json.JSONDecodeError:
            continue
        if e.get("card") == a.id:
            log.append(e)
    L = [f'# Relatorio {c["id"]} - {c["title"]}', "", "## Contexto", c["request"], "",
         "## Criterios", *[f"- {x}" for x in c["criteria"]], "", "## Donos",
         *[f'- {s["owner"]}: {", ".join(s["paths"])}' for s in c["slices"]], "", "## Evidencia"]
    def line(e):
        return f'- {e["check"]}: **{e["status"]}** ({e.get("kind", "read")}) {e["note"]} {e["ref"]}'.rstrip()

    if criteria_of(c):
        L[-2:-1] = ["", "## Prova por criterio",
                    *[f"- {crit} ({kind}): {criterion_state(c, crit)[1]}" for crit, kind in criteria_of(c).items()], ""]
    current = list(effective(c))
    L += [line(e) for e in current] or ["- (nenhuma)"]
    old = [e for e in c["evidence"] if e not in current]
    if old:
        L += ["", "## Historico substituido (nao vale como evidencia atual)", *[line(e) for e in old]]
    L += ["", "## Orcamento", *budget_report(c)]
    deliveries = [f'- {d["kind"]}: {d["url"]}' for d in c["delivery"]] or ["- (nenhuma)"]
    L += ["", "## Gates", *[f"- {g}: {s}" for g, s in c["gates"].items()], "", "## Entrega",
          *deliveries, "", "## Issues", *([f"- #{n}" for n in c.get("issues", [])] or ["- (nenhuma)"]),
          "", "## Pendencias fora da Factory (followups)",
          *([f'- [{"x" if f["status"] == "done" else " "}] {f["text"]}' for f in c.get("followups", [])] or ["- (nenhuma)"]),
          "", f'## Desfecho\n{c["outcome"] or c["column"]}']
    if c["outcome"] == "aceito-com-ressalvas":
        L.append("\nRessalva: o release foi aceito; testes do produto continuam com quem opera o repositorio.")
    if c["blocked_reason"]:
        L.append(f'\nBloqueio: {c["blocked_reason"]}')
    L += ["", "## Proximo passo", next_step(c), "", "## Trilha",
          *[f'- {e["ts"]} [{e["actor"]}] {e["event"]} {e["detail"]}'.rstrip() for e in log]]
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"{a.id}.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    trail(a.id, a.actor, "report", str(out.name))
    print(f"factory/reports/{a.id}.md")


def next_step(c):
    if c["column"] == "blocked":
        return f"Desbloquear: {unblock_hint(c)}"
    if c["column"] == "done":
        if c.get("outcome") == "aceito":
            return "Ciclo concluido com evidencia de execucao observada."
        return "Operador do repositorio roda build e suite do produto (NOT_RUN) e faz o merge manual."
    if c["column"] != "review" and at_budget_limit(c):
        return f"Orcamento no limite. Liberar mais agentes (decisao de pessoa): {budget_step(c)}"
    return "Avancar o ciclo ate o proximo gate."


def build_parser():
    p = argparse.ArgumentParser(prog="factory")
    p.add_argument("--actor", default="chief-of-staff")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args):
        s = sub.add_parser(name)
        for flags, kw in args:
            s.add_argument(*flags, **kw)
        s.set_defaults(fn=fn)

    idarg = (("id",), {})
    add("open", cmd_open, (("--title",), {"required": True}), (("--request",), {"required": True}),
        (("--criterion",), {"action": "append"}), (("--issue",), {"action": "append", "type": int}))
    add("triage", cmd_triage, idarg)
    add("spec", cmd_spec, idarg, (("--text",), {"required": True}))
    add("gate", cmd_gate, idarg, (("name",), {}), (("action",), {"choices": ["suspend", "approve", "refuse"]}),
        (("--by",), {}))
    add("plan", cmd_plan, idarg, (("--slice",), {"action": "append", "required": True}))
    add("replan", cmd_replan, idarg, (("--reason",), {"required": True}))
    add("unblock", cmd_unblock, idarg, (("--reason",), {"required": True}), (("--title",), {}), (("--request",), {}),
        (("--criterion",), {"action": "append"}), (("--by",), {}), (("--pr",), {}))
    add("followup", cmd_followup, idarg, (("--add",), {}), (("--done",), {"type": int}), (("--by",), {}), (("--note",), {}))
    add("followups", cmd_followups, (("--json",), {"action": "store_true"}))
    add("link-issue", cmd_link_issue, idarg, (("--issue",), {"type": int, "required": True}))
    add("evidence", cmd_evidence, idarg, (("--check",), {"required": True}), (("--status",), {"required": True}),
        (("--note",), {}), (("--ref",), {}), (("--kind",), {"default": "read"}))
    add("prove", cmd_prove, idarg, (("--run",), {}), (("--criterion",), {}), (("--by",), {}), (("--ref",), {}),
        (("--reason",), {}), (("--waive",), {"action": "store_true"}))
    add("ingest", cmd_ingest, idarg, (("--file",), {"default": "-"}), (("--json",), {}), (("--diff",), {}))
    add("wiki-clean", cmd_wiki_clean, idarg)
    add("scope-check", cmd_scope_check, idarg, (("--owner",), {}), (("--not-owner",), {}), (("paths",), {"nargs": "+"}))
    add("rework", cmd_rework, idarg, (("--reason",), {"required": True}))
    add("budget", cmd_budget, idarg, (("--add",), {"type": int, "required": True}), (("--by",), {"required": True}),
        (("--reason",), {"required": True}))
    add("delivery", cmd_delivery, idarg, (("--kind",), {"required": True}), (("--url",), {"required": True}))
    add("move", cmd_move, idarg, (("column",), {}))
    add("wave", cmd_wave, (("--json",), {"action": "store_true"}))
    add("board", cmd_board, (("--json",), {"action": "store_true"}))
    add("show", cmd_show, idarg)
    add("verify-trail", cmd_verify_trail, (("--anchor",), {}), (("--strict",), {"action": "store_true"}))
    add("stats", cmd_stats)
    add("report", cmd_report, idarg)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.cmd != "open":  # open troca o texto e deixa a triagem bloquear; o resto recusa antes de gravar
            for name, v in vars(a).items():
                if any(isinstance(x, str) and STRONG_SECRET_RE.search(x) for x in (v if isinstance(v, list) else [v])):
                    raise FactoryError(f"segredo detectado em '{name}': nada foi gravado")
            for name in ("text", "reason", "note", "add", "by"):
                if isinstance(getattr(a, name, None), str):
                    setattr(a, name, mask_secrets(getattr(a, name)))
        with locked():
            a.fn(a)
    except FactoryError as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
