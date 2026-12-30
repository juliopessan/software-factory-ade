#!/usr/bin/env python3
"""PreToolUse(Bash) da Software Factory.

Analisa o comando por TOKENS (shlex), nao por regex sobre texto: aspas, escapes e concatenacao sao
resolvidos antes das regras (`git "merge"`, `mer""ge`, `g\\it`, `'main'` viram o que o shell executaria),
e texto de mensagem (commit, comentario) nunca e confundido com comando.

Dois modos:
  * PRINCIPAL (sessao do orquestrador/humano): lista negra por tokens. E um cinto de seguranca contra
    erro e prompt injection, NAO uma sandbox: `python3 -c`, scripts externos e geracao dinamica de
    comandos continuam possiveis (documentado em docs/specs/factory-spec.md).
  * ESTRITO (subagentes: qa, security, docs, pr-review, integrations, builder, ...): LISTA DE PERMISSAO.
    Revisores so leem; so `pr-review` comenta e so `integrations` abre issue/work item/PR em rascunho.
    So o `builder` roda verificacao local (tsc --noEmit, vitest run, jest, pytest, unittest), sem watch,
    sem gravar arquivo e sem instalar pacote. O resultado continua sendo dele, nao evidencia de execucao.
    Detecta subagente por `agent_id` no payload (ou FACTORY_BASH_MODE=strict).

Falha FECHADA: qualquer erro inesperado aqui bloqueia o comando (exit 2).
"""
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from _common import PROJECT, STRONG_SECRET_RE, deny, factory_home, read_input


def fwd(p):
    """Caminho com `/`: as comparacoes abaixo usam posixpath, que nao entende `\\` (Windows) e deixaria o guard abrir."""
    return str(p).replace("\\", "/")


_DRIVE = re.compile(r"^[A-Za-z]:/")


def pjoin(base, p):
    """posixpath.join que entende caminho absoluto do Windows (`C:/x`): sem isso `cd C:/x` vira `<cwd>/C:/x`.
    Com letra de unidade, `..` para na raiz (`D:/`): o normpath puro trataria `D:` como pasta e a apagaria."""
    p = fwd(p)
    joined = p if _DRIVE.match(p) else posixpath.join(fwd(base), p)
    if _DRIVE.match(joined):
        return joined[:2] + posixpath.normpath("/" + joined[2:].lstrip("/"))
    return posixpath.normpath(joined)

PROTECTED_BRANCHES = {"main", "master"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
WRAPPERS = {"env", "command", "builtin", "sudo", "doas", "nohup", "time", "exec", "nice", "ionice",
            "stdbuf", "setsid", "timeout", "xargs"}
WRAPPER_OPT_WITH_VALUE = {"-n", "-u", "-g", "-I", "-P", "-L", "-d", "-E", "-s", "-c", "-p", "-t", "-k", "-S"}
FALSY = {"false", "0", "no", "f", "off", "n"}
WRITE_REDIR = {">", ">>", ">|", "&>", "&>>"}
REDIR_RE = re.compile(r"^(>>?|>\||>&|&>>?|<<<?|<&?|<)$")
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
SENSITIVE_READ_RE = re.compile(r"(^|/)(\.env[^/]*|[^/]*\.pem|[^/]*\.key|id_(rsa|ed25519|ecdsa)[^/]*|\.netrc|\.git-credentials"
                               r"|\.ccr|\.aws|\.ssh|\.npmrc|\.pypirc|credentials(\.json)?"
                               r"|\.docker|\.kube|\.gnupg|\.config/gh|\.git/config|\.credentials(\.json)?)(/|$)", re.I)
STATE_NAMES = ("cards", "specs", "reports", "trail.jsonl", "dispatch.jsonl", ".lock", ".guard")
GH_DENY_GROUPS = {"release", "secret", "variable", "auth", "ssh-key", "gpg-key", "extension", "alias",
                  "codespace", "ruleset", "cache"}
DESTRUCTIVE = {"rm", "shred", "unlink", "rmdir"}
WRITERS_ALL_ARGS = DESTRUCTIVE | {"truncate", "tee", "touch", "chmod", "chown", "chgrp", "mv", "ln"}
WRITERS_DEST_ONLY = {"cp", "install", "rsync"}


class Ctx:
    def __init__(self, cwd, strict=False, role="read", depth=0, vars_=None):
        self.cwd, self.strict, self.role, self.depth = cwd, strict, role, depth
        self.vars = vars_ if vars_ is not None else {}

    def child(self):
        return Ctx(self.cwd, self.strict, self.role, self.depth + 1, dict(self.vars))


ASSIGN_RE = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.S)


def expand(tok, ctx):
    """Expande $VAR/${VAR}/${VAR:-padrao} estaticamente (variaveis atribuidas antes + $PWD). O que sobrar vira 'dinamico'."""
    env = dict(ctx.vars)
    env.setdefault("PWD", fwd(ctx.cwd or PROJECT))
    tok = re.sub(r"\$\{([A-Za-z_]\w*):-([^}]*)\}", lambda m: env.get(m.group(1)) or m.group(2), tok)
    return re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda m: env.get(m.group(1), m.group(0)), tok)


# ------------------------------------------------------------------ parsing
def _unquoted(cmd):
    """Indices de `cmd` fora de aspas simples/duplas e nao escapados."""
    out, q, i, esc = set(), None, 0, -1
    while i < len(cmd):
        c = cmd[i]
        if q == "'":
            if c == "'":
                q = None
        elif q == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                q = None
        elif c == "\\":
            esc = i + 1  # caractere escapado: nao conta como separador
            i += 1
        elif c == "#" and (i == 0 or (cmd[i - 1] in " \t\n;&|()" and i - 1 != esc)):
            j = cmd.find("\n", i)  # comentario ate o fim da linha: um '<<' ali NAO e heredoc
            i = len(cmd) if j == -1 else j - 1
        elif c in "'\"":
            q = c
        elif c == "$" and cmd[i + 1:i + 2] == "{":
            j = cmd.find("}", i)  # ${...}: pula o conteudo
            i = len(cmd) if j == -1 else j
        else:
            out.add(i)
        i += 1
    return out


def split_heredocs(cmd):
    """Separa corpos de heredoc. So conta '<<' fora de aspas: `echo '<<EOF'` seguido de uma linha real e de `EOF`
    nao pode transformar a linha real em 'corpo' (o shell a executa). Corpo de heredoc com delimitador sem aspas
    expande $(...) e crase: negado (use <<'EOF')."""
    bodies, out, pos, last = [], [], 0, 0
    free = _unquoted(cmd)
    while True:
        m = HEREDOC_RE.search(cmd, pos)
        if not m:
            break
        # na duvida NAO remove o corpo: as linhas passam a ser analisadas como comandos (falha segura)
        if (m.start() not in free or cmd[max(0, m.start() - 1):m.start()] == "<"  # '<<<' here-string
                or (m.group(3) and m.group(3)[0] not in " \t;|&)<>")):          # delimitador que o regex nao cobre
            pos = m.start() + 2
            continue
        if not m.group(1) and ("$(" in m.group(4) or "`" in m.group(4)):
            deny("heredoc com delimitador sem aspas executa $(...)/crase do corpo: use <<'EOF' (delimitador entre aspas)")
        start = cmd.rfind("\n", 0, m.start()) + 1
        bodies.append((cmd[start:m.end(3)], m.group(4)))
        out.append(cmd[last:m.start()])
        out.append("<<" + m.group(2) + m.group(3))
        last = pos = m.end()
    out.append(cmd[last:])
    return "".join(out), bodies


def tokenize(text):
    lx = shlex.shlex(text, posix=True, punctuation_chars=";&|<>()\n")
    lx.whitespace, lx.whitespace_split, lx.commenters = " \t\r", True, ""
    return list(lx)


def is_sep(t):
    return bool(t) and set(t) <= set(";&|()\n")


def segments(tokens):
    segs, cur, redirs, before = [], [], [], None

    def close(sep):
        nonlocal cur, redirs, before
        if cur or redirs:
            segs.append({"argv": cur, "redirs": redirs, "before": before})
        cur, redirs, before = [], [], sep
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if is_sep(t):
            close(t)
        elif REDIR_RE.match(t):
            redirs.append((t, tokens[i + 1] if i + 1 < len(tokens) else ""))
            i += 1
        else:
            cur.append(t)
        i += 1
    close(None)
    return segs


def dynamic(t):
    return "$" in t or "`" in t


# --------------------------------------------------------------------- paths
def protected_paths():
    home = fwd(os.path.realpath(factory_home()))
    return [posixpath.join(home, n) for n in STATE_NAMES]


def resolve_prefix(tok, ctx):
    """Caminho absoluto do trecho estatico do token (antes de glob). None = nao resolvivel ($VAR)."""
    t = os.path.expanduser(tok)
    if t.startswith("$") or "`" in t:
        return None, False
    m = re.search(r"[*?\[{$`]", t)
    static = t[:m.start()] if m else t
    base = fwd(ctx.cwd or PROJECT)
    p = pjoin(base, static) if static else base
    return p, m is not None


def hits_protected(tok, ctx, ancestor=False):
    p, glob = resolve_prefix(tok, ctx)
    if p is None:
        return False
    p = p.casefold()  # macOS e Windows abrem factory/Cards como factory/cards
    for q in map(str.casefold, protected_paths()):
        if p == q or p.startswith(q + "/"):
            return True
        if glob and q.startswith(p.rstrip("/")):
            return True
        if ancestor and q.startswith(p.rstrip("/") + "/"):
            return True
    return False


def has_git_dir(tok, ctx):
    p, glob = resolve_prefix(tok, ctx)
    if p is None:
        return False
    if ".git" in Path(p.casefold()).parts:
        return True
    if glob:  # .g*  .gi?  .[g]it : o trecho estatico antes do glob e prefixo de ".git"
        static = re.split(r"[*?\[{$`]", os.path.expanduser(tok), maxsplit=1)[0]
        last = static.rsplit("/", 1)[-1]
        return last.startswith(".") and ".git".startswith(last)
    return False


def check_write_target(tok, ctx, ancestor=False, what="escrita"):
    if dynamic(tok):
        deny(f"{what} com alvo dinamico ({tok}): variavel nao resolvida ou substituicao impede verificar estado/.git")
    if hits_protected(tok, ctx, ancestor):
        deny(f"{what} em estado da Factory ({tok}): so via `python3 factory/factory.py`")
    if has_git_dir(tok, ctx) and (ancestor or what == "redirecionamento"):
        deny(f"{what} em .git ({tok})")


# ----------------------------------------------------------------------- git
def current_branch(d):
    if d is None:
        return ""
    for sub in (["symbolic-ref", "--short", "HEAD"], ["rev-parse", "--abbrev-ref", "HEAD"]):
        try:
            out = subprocess.run(["git", "-C", str(d), *sub], capture_output=True, text=True, timeout=5)
            if out.returncode == 0 and out.stdout.strip() and out.stdout.strip() != "HEAD":
                return out.stdout.strip()
        except Exception:
            pass
    return ""


def parse_git(argv, ctx):
    i, c_dir = 1, None
    while i < len(argv) and argv[i].startswith("-"):
        t = argv[i]
        if t in ("-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "-c"):
            val = argv[i + 1] if i + 1 < len(argv) else ""
            if t == "-C":
                c_dir = val
            if t in ("-c", "--config-env") and re.search(r"alias|hookspath", val, re.I):
                deny(f"git {t} {val}: alias/hooksPath nao podem ser alterados por comando")
            i += 2
        else:
            i += 1
    sub = argv[i] if i < len(argv) else ""
    if dynamic(sub):
        deny("subcomando git dinamico ($VAR/substituicao): nao e possivel verificar")
    repo = ctx.cwd
    if c_dir is not None:
        repo = None if dynamic(c_dir) else Path(pjoin(ctx.cwd or PROJECT, os.path.expanduser(c_dir)))
    return sub, argv[i + 1:], repo


def check_push(args, repo):
    if any(dynamic(t) for t in args):
        deny("git push com argumento/refspec dinamico ($VAR/substituicao nao resolvida): use branch literal")
    flags = [t for t in args if t.startswith("-")]
    pos = [t for t in args if not t.startswith("-")]
    for t in flags:
        if t.startswith("--"):
            name = t.split("=", 1)[0]
            for bad in ("--force", "--force-with-lease", "--force-if-includes", "--delete", "--mirror", "--prune",
                        "--all", "--branches"):  # os dois ultimos levam a main junto
                if len(name) >= 3 and bad.startswith(name):
                    deny(f"git push {t}: force-push, delecao de ref, mirror e push de todas as branches sao proibidos")
        elif re.fullmatch(r"-[A-Za-z]+", t) and any(c in "fd" for c in t[1:]):
            deny(f"git push {t}: -f/-d (force/delete) proibidos, inclusive combinados")
    if len(pos) <= 1:
        cb = current_branch(repo)
        if cb in PROTECTED_BRANCHES or cb == "":
            deny("git push sem refspec explicito em branch protegida/desconhecida: use `git push -u origin <branch-de-trabalho>`")
    for r in pos[1:]:
        if r.startswith("+"):
            deny(f"git push {r}: refspec com '+' e force-push")
        if "*" in r:
            deny(f"git push {r}: refspec com glob proibido")
        if ":" in r:
            src, dst = r.split(":", 1)
            if src == "":
                deny(f"git push {r}: delecao de ref remoto proibida")
        else:
            src, dst = r, r
        ref = (dst or src).removeprefix("refs/").removeprefix("heads/")  # o git aceita main, heads/main e refs/heads/main
        if ref.casefold() in PROTECTED_BRANCHES or ref.casefold().removeprefix("remotes/origin/") in PROTECTED_BRANCHES:
            deny(f"git push para {ref}: branch protegida (use branch de trabalho e PR)")
        if ref in ("HEAD", "@") or src in ("HEAD", "@"):
            cb = current_branch(repo)
            if cb in PROTECTED_BRANCHES or cb == "":
                deny("git push HEAD estando em branch protegida/desconhecida")


def check_git_main(argv, ctx):
    sub, args, repo = parse_git(argv, ctx)
    pos = [a for a in args if not a.startswith("-")]
    if sub == "merge":
        deny("git merge: a Factory nao faz merge")
    if sub in ("filter-branch", "filter-repo", "update-ref", "replace", "clean"):
        deny(f"git {sub}: reescrita de historico/referencias proibida")
    if sub == "symbolic-ref" and len(pos) >= 2:
        deny("git symbolic-ref alterando HEAD/ref")
    if sub == "reset" and "--hard" in args:
        deny("git reset --hard: destrutivo")
    if sub == "reflog" and any(a in ("expire", "delete") for a in args):
        deny("git reflog expire/delete")
    if sub == "pull" and "--ff-only" not in args:
        deny("git pull sem --ff-only pode criar merge: use fetch + fast-forward explicito")
    if sub == "config" and any(re.search(r"alias|hookspath", a, re.I) for a in args):
        deny("git config alias/core.hooksPath proibido")
    if sub in ("branch", "checkout", "switch"):
        forcing = any(a in ("-f", "--force", "-D", "-d", "-m", "-M", "-B", "-C", "--delete", "--move", "--force-create") for a in args)
        if forcing and any(p in PROTECTED_BRANCHES or p.endswith(("/main", "/master")) for p in pos):
            deny(f"git {sub} forcando/apagando branch protegida")
    if sub == "push":
        check_push(args, repo)
    if sub in ("checkout", "restore", "rm", "mv", "stash", "reset", "switch"):
        skip_next = False
        for t in args:
            if skip_next:
                skip_next = False
                continue
            if sub == "stash" and t in ("-m", "--message"):
                skip_next = True
                continue
            if not t.startswith("-"):
                check_write_target(t, ctx, ancestor=True, what=f"git {sub}")


# ------------------------------------------------------------------------ gh
def parse_gh_api(argv):
    """argv = ['gh','api',...]. Devolve (metodo, campos, tem_input, endpoint normalizado)."""
    method, fields, has_input, endpoint = None, {}, False, None
    val_flags = {"-H", "--header", "--jq", "-q", "-t", "--template", "--hostname", "--cache", "-p", "--preview"}
    i = 2
    while i < len(argv):
        t = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if t in ("-X", "--method"):
            method, i = nxt.upper(), i + 2
            continue
        if t.startswith("--method="):
            method = t.split("=", 1)[1].upper()
        elif t.startswith("-X") and len(t) > 2:
            method = t[2:].upper()
        elif t in ("-f", "-F", "--field", "--raw-field"):
            k, _, v = nxt.partition("=")
            fields[k.casefold()] = v
            i += 2
            continue
        elif t.startswith(("--field=", "--raw-field=")):
            k, _, v = t.split("=", 1)[1].partition("=")
            fields[k.casefold()] = v
        elif re.fullmatch(r"-[fF].+", t):
            k, _, v = t[2:].partition("=")
            fields[k.casefold()] = v
        elif t == "--input" or t.startswith("--input="):
            has_input = True
            i += 2 if t == "--input" else 1
            continue
        elif t in val_flags:
            i += 2
            continue
        elif not t.startswith("-") and endpoint is None:
            endpoint = t
        i += 1
    ep = unquote(endpoint or "").casefold()
    if ep.startswith("http"):
        ep = urlparse(ep).path
    return method, fields, has_input, ep.strip("/")


API_WRITE_ALLOW = [
    (r"repos/[^/]+/[^/]+/issues", {"POST"}),
    (r"repos/[^/]+/[^/]+/issues/\d+", {"PATCH"}),
    (r"repos/[^/]+/[^/]+/issues/\d+/comments", {"POST"}),
    (r"repos/[^/]+/[^/]+/issues/\d+/(labels|assignees)", {"POST", "PUT", "DELETE"}),
    (r"repos/[^/]+/[^/]+/(milestones|labels)", {"POST"}),
    (r"repos/[^/]+/[^/]+/(milestones|labels)/[^/]+", {"PATCH"}),
]
ROLE_API_WRITE = {  # estrito: o que cada papel pode escrever via gh api
    "pr-review": [r"repos/[^/]+/[^/]+/issues/\d+/comments"],
    "integrations": [r"repos/[^/]+/[^/]+/issues", r"repos/[^/]+/[^/]+/issues/\d+/comments",
                     r"repos/[^/]+/[^/]+/issues/\d+/(labels|assignees)", r"repos/[^/]+/[^/]+/pulls"],
}


def check_gh_api(argv):
    method, fields, has_input, ep = parse_gh_api(argv)
    if "graphql" in ep:
        deny("gh api graphql proibido (mutations de merge/approve): use REST")
    if has_input:
        deny("gh api --input: corpo opaco nao e verificavel")
    if "draft" in fields and fields["draft"].casefold() in FALSY:
        deny("gh api draft=false: PRs ficam em rascunho")
    if fields.get("event", "").upper() == "APPROVE" or "merge_method" in fields:
        deny("gh api: aprovacao/merge de PR proibidos")
    write = (method not in (None, "GET")) or (method is None and bool(fields))
    if not write:
        return
    verb = method or "POST"
    if re.fullmatch(r"repos/[^/]+/[^/]+/pulls", ep) and verb == "POST":
        if fields.get("draft", "").casefold() != "true":
            deny("gh api POST pulls exige draft=true")
        if fields.get("head", "").removeprefix("refs/heads/") in PROTECTED_BRANCHES:
            deny("PR com head em branch protegida")
        return
    if not any(re.fullmatch(pat, ep) and verb in verbs for pat, verbs in API_WRITE_ALLOW):
        deny(f"gh api {verb} {ep or '?'}: escrita fora da allowlist (issues, comentarios, labels, PR em rascunho)")


def check_gh_main(argv):
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in ("-R", "--repo", "--hostname") else 1
    group = argv[i] if i < len(argv) else ""
    action = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("-") else ""
    if dynamic(group) or dynamic(action):
        deny("subcomando gh dinamico ($VAR/substituicao): nao e possivel verificar")
    rest = argv[i + 2:] if action else argv[i + 1:]
    if group in GH_DENY_GROUPS:
        deny(f"gh {group}: fora do escopo da Factory")
    if group == "repo" and action not in ("view", "list", "clone", ""):
        deny(f"gh repo {action}: proibido")
    if group == "workflow" and action not in ("list", "view"):
        deny(f"gh workflow {action}: proibido")
    if group == "run" and action not in ("view", "list", "watch", "download"):
        deny(f"gh run {action}: proibido")
    if group == "issue" and action == "delete":
        deny("gh issue delete: proibido")
    if group == "pr":
        if action in ("merge", "close", "review"):
            deny(f"gh pr {action}: a Factory nunca aprova, mescla ou fecha PR (o merge e humano no GitHub)")
        if action == "create":
            if any(re.fullmatch(r"--draft=(false|0|no|f|off|n)", t, re.I) for t in rest):
                deny("gh pr create --draft=false")
            if not any(t in ("--draft", "-d") or re.fullmatch(r"--draft=(true|1|yes|t|on|y)", t, re.I) for t in rest):
                deny("gh pr create sem --draft: a Factory so abre PR em rascunho")
    if group == "api":
        check_gh_api(["gh"] + argv[i:])


# -------------------------------------------------------------- other tools
def check_curl_like(name, argv):
    if "github.com" not in " ".join(argv):
        return
    method_write = any(argv[i] in ("-X", "--request") and argv[i + 1].upper() != "GET" for i in range(len(argv) - 1))
    data = any(t in ("-d", "-F", "-T", "--json", "--upload-file") or t.startswith(("--data", "--form")) for t in argv)
    if method_write or data:
        deny(f"{name} com escrita para github.com: use gh api (com allowlist)")


def check_az(argv):
    t = [a.casefold() for a in argv[1:]]
    if "repos" in t and "pr" in t and any(x in t for x in ("update", "set-vote", "complete", "create")):
        deny("az repos pr (update/set-vote/complete): a Factory nao mescla nem aprova")


def check_writers(name, argv, ctx):
    args = argv[1:]
    non_opt = [a for a in args if not a.startswith("-")]
    if name in WRITERS_ALL_ARGS:
        for a in non_opt:
            check_write_target(a, ctx, ancestor=name in DESTRUCTIVE or name == "mv", what=name)
    elif name in WRITERS_DEST_ONLY and non_opt:
        check_write_target(non_opt[-1], ctx, what=name)
        for i, a in enumerate(args):
            if a in ("-t", "--target-directory") and i + 1 < len(args):
                check_write_target(args[i + 1], ctx, what=name)
    elif name == "dd":
        for a in args:
            if a.startswith("of="):
                check_write_target(a[3:], ctx, what="dd")
    elif name in ("sed", "perl", "ruby"):
        if any(re.fullmatch(r"-[A-Za-z]*i[A-Za-z0-9.]*", a) or a.startswith("--in-place") for a in args):
            for a in non_opt:
                check_write_target(a, ctx, what=f"{name} -i")
    elif name in ("curl", "wget"):
        for i, a in enumerate(args):
            if a in ("-o", "--output", "-O", "-P", "--directory-prefix") and i + 1 < len(args):
                check_write_target(args[i + 1], ctx, what=name)
    elif name in ("tar", "unzip"):
        for i, a in enumerate(args):
            if a in ("-C", "-d") and i + 1 < len(args):
                check_write_target(args[i + 1], ctx, ancestor=True, what=name)
    elif name == "find":
        paths = []
        for a in args:
            if a.startswith(("-", "(", "!")):
                break
            paths.append(a)
        if any(a in ("-delete", "-fprint", "-fprint0", "-fls") for a in args):
            for a in paths or ["."]:
                check_write_target(a, ctx, ancestor=True, what="find -delete")
        for i, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                inner = args[i + 1:]
                inner_name = posixpath.basename(inner[0]) if inner else ""
                if inner_name in WRITERS_ALL_ARGS | WRITERS_DEST_ONLY | {"dd", "sed", "perl"}:
                    deny(f"find -exec {inner_name}: alvo nao verificavel (use caminhos explicitos)")
                analyze_argv([t for t in inner if t not in ("{}", "+")], ctx, None)


# ------------------------------------------------------------------ analysis
def unwrap(argv):
    for _ in range(8):
        while argv and re.match(r"^[A-Za-z_]\w*=", argv[0]):
            argv = argv[1:]
        if not argv:
            return []
        first = argv[0]
        if dynamic(first) or first.startswith("("):
            deny("comando dinamico ($VAR/substituicao no lugar do executavel): nao e possivel verificar")
        if posixpath.basename(first) not in WRAPPERS:
            return argv
        name, rest, i = posixpath.basename(first), argv[1:], 0
        while i < len(rest) and (rest[i].startswith("-") or re.match(r"^[A-Za-z_]\w*=", rest[i])):
            i += 2 if rest[i] in WRAPPER_OPT_WITH_VALUE else 1
        if name == "timeout" and i < len(rest):
            i += 1
        argv = rest[i:]
    deny("encadeamento excessivo de wrappers")


def analyze_argv(argv, ctx, seg):
    argv = unwrap(argv)
    if not argv:
        return
    name = posixpath.basename(argv[0])
    args = argv[1:]
    if (argv[0].startswith(("./", "../")) or name.endswith(".sh")) and name not in SHELLS and not name.endswith("wt.sh"):
        deny(f"{argv[0]}: script externo nao verificavel (so factory/wt.sh)")
    if name in SHELLS:
        if "-c" in args:
            i = args.index("-c")
            if i + 1 < len(args):
                analyze(args[i + 1], ctx.child())
            return
        script = next((a for a in args if not a.startswith("-")), None)
        if seg and seg.get("before") in ("|", "|&") and script is None:
            deny("pipe para shell: conteudo nao verificavel")
        if script is not None and not (script.endswith("wt.sh") or "-n" in args):
            deny(f"{name} {script}: script externo nao verificavel (so factory/wt.sh)")
        return
    if name == "eval":
        analyze(" ".join(args), ctx.child())
        return
    if name in ("source", ".", "alias", "unalias"):
        deny(f"{name}: carrega comandos nao verificaveis / redefine comandos")
    if name == "ocr" and args[:2] not in (["delegate", "preview"], ["delegate", "rule"]):
        deny("ocr so em modo delegacao (delegate preview|rule): review/scan/config usam chave de modelo e enviam codigo a terceiros")
    if name == "git":
        check_git_main(argv, ctx)
    elif name == "gh":
        check_gh_main(argv)
    elif name == "az":
        check_az(argv)
    elif name in ("curl", "wget", "http", "https"):
        check_curl_like(name, argv)
    check_writers(name, argv, ctx)


def main_check(segs, ctx):
    for seg in segs:
        seg["argv"] = [expand(t, ctx) for t in seg["argv"]]
        seg["redirs"] = [(op, expand(t, ctx)) for op, t in seg["redirs"]]
        argv0 = seg["argv"]
        if argv0 and all(ASSIGN_RE.match(t) for t in argv0):          # NOME=valor; (sozinho)
            for t in argv0:
                k, v = ASSIGN_RE.match(t).groups()
                ctx.vars[k] = v
            continue
        if argv0 and posixpath.basename(argv0[0]) in ("export", "declare", "local", "readonly", "typeset"):
            for t in argv0[1:]:
                m = ASSIGN_RE.match(t)
                if m:
                    ctx.vars[m.group(1)] = m.group(2)
            continue
        for op, tgt in seg["redirs"]:
            if op in WRITE_REDIR or (op == ">&" and not re.fullmatch(r"\d+|-", tgt)):
                check_write_target(tgt, ctx, what="redirecionamento")
        argv = seg["argv"]
        if argv and posixpath.basename(argv[0]) in ("cd", "pushd"):
            tgt = argv[1] if len(argv) > 1 else os.path.expanduser("~")
            ctx.cwd = None if (dynamic(tgt) or tgt == "-") else Path(pjoin(ctx.cwd or PROJECT, os.path.expanduser(tgt)))
            continue
        analyze_argv(argv, ctx, seg)


# ----------------------------------------------------------------- estrito
READ_CMDS = {"cat", "ls", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "sort", "uniq", "cut", "tr", "diff",
             "stat", "file", "pwd", "echo", "printf", "true", "false", "base64", "basename", "dirname", "realpath",
             "test", "[", "date", "which", "nl", "tac", "rev", "column", "jq", "sed", "find"}
GIT_READ = {"diff", "log", "show", "status", "rev-parse", "rev-list", "ls-files", "ls-tree", "cat-file", "grep",
            "blame", "shortlog", "describe", "merge-base", "name-rev", "diff-tree", "show-ref", "for-each-ref",
            "branch", "remote", "symbolic-ref", "config", "worktree", "tag", "reflog"}
GH_READ = {("pr", "view"), ("pr", "diff"), ("pr", "checks"), ("pr", "list"), ("pr", "status"), ("issue", "view"),
           ("issue", "list"), ("issue", "status"), ("run", "view"), ("run", "list"), ("repo", "view"),
           ("workflow", "list"), ("workflow", "view")}
GH_ROLE_EXTRA = {"pr-review": {("pr", "comment")},
                 "integrations": {("pr", "comment"), ("pr", "create"), ("pr", "ready"),
                                  ("issue", "create"), ("issue", "comment"), ("issue", "edit")}}
FILE_READERS = {"cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "sort", "uniq", "cut", "diff", "stat",
                "file", "nl", "tac", "rev", "column", "jq", "sed", "find", "ls", "base64"}


def read_roots():
    proj = Path(PROJECT).resolve()
    return [str(proj), str(proj.parent / "wt"), "/tmp", "/var/tmp",
            os.path.realpath("/tmp"), os.path.realpath("/var/tmp")]


def _load_strict_table():
    try:
        return json.loads((Path(__file__).resolve().parent / "strict_allowlist.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # sem tabela: segue so com as checagens anteriores


STRICT_TABLE = _load_strict_table()


def _tmp_roots():
    """/tmp e /var/tmp pelo nome e pelo realpath (no macOS: /private/tmp e /private/var/tmp)."""
    return {"/tmp", "/var/tmp", os.path.realpath("/tmp").replace(os.sep, "/"), os.path.realpath("/var/tmp").replace(os.sep, "/")}


def _is_tmp_listing(real, roots=None):
    """True para a raiz de /tmp (ou /var/tmp) e para /tmp/claude-*[/s]: listar isso expoe sessoes de outros agentes."""
    real = real.replace(os.sep, "/")
    return any(real == r or re.fullmatch(re.escape(r) + r"/claude-[^/]+(/s)?", real) for r in (roots or _tmp_roots()))


def _in_roots(real):
    return any(real == r or real.startswith(r + os.sep) for r in read_roots())


def _check_path(a, ctx, role):
    """Posicional de leitor: dentro das raizes (realpath: symlink de nome simples tambem), sem '~', sem listar /tmp.
    Com glob (* ? [), checa o padrao e cada caminho que o shell vai expandir."""
    if re.search(r"[*?\[]", a):
        import glob as _glob
        base = str(ctx.cwd or PROJECT)
        pat = a if os.path.isabs(a) else os.path.join(base, a)
        head, tail = (re.split(r"[*?\[]", pat, maxsplit=1) + [""])[:2]
        if ".." in tail.replace("\\", "/").split("/"):
            strict_fail(f"'..' depois de glob nao e permitido (o padrao pode apontar para fora): {a}", role)
        for p in [os.path.dirname(head) or "/"] + _glob.glob(pat):
            _check_path_one(p, a, ctx, role)
        return
    _check_path_one(a, a, ctx, role)


def _check_path_one(a, shown, ctx, role):
    if a.startswith("~"):
        strict_fail("leitura em '~' (home) nao permitida: so projeto, ../wt e /tmp", role)
    if "/" in a or a.startswith(".") or os.path.lexists(os.path.join(str(ctx.cwd or PROJECT), a)):
        real = os.path.realpath(os.path.join(str(ctx.cwd or PROJECT), a))
        if not _in_roots(real):
            strict_fail(f"leitura fora das raizes de trabalho (projeto, ../wt, /tmp): {shown}", role)
        if _is_tmp_listing(real):
            strict_fail(f"listar {shown} nao e permitido (so arquivos nomeados em /tmp)", role)
        if SENSITIVE_READ_RE.search(real.replace(os.sep, "/")):
            strict_fail(f"leitura de arquivo sensivel (.env, chaves, credenciais): {shown}", role)


_MAX_WALK_ENTRIES = 25000


def _check_tree(a, ctx, role, skip_hidden=False):
    """Varredura recursiva (grep -r, rg, find, ls -R): confere cada entrada alcancada na arvore,
    inclusive symlinks para fora das raizes e arquivos sensiveis (.env, chaves, .git/config)."""
    import glob as _glob
    base = str(ctx.cwd or PROJECT)
    raw = a if os.path.isabs(a) else os.path.join(base, a)
    targets = (_glob.glob(raw) or [raw]) if re.search(r"[*?\[]", a) else [raw]
    seen = 0
    for start in targets:
        if not os.path.lexists(start):
            continue
        real_start = os.path.realpath(start)
        if not _in_roots(real_start):
            strict_fail(f"varredura recursiva fora das raizes de trabalho: {a}", role)
        if _is_tmp_listing(real_start):
            strict_fail(f"varredura recursiva em {a} nao e permitida", role)
        if SENSITIVE_READ_RE.search(start.replace(os.sep, "/")) or SENSITIVE_READ_RE.search(real_start.replace(os.sep, "/")):
            strict_fail(f"varredura recursiva alcanca arquivo/diretorio sensivel: {a}", role)
        if not os.path.isdir(real_start):
            continue
        for dirpath, dirnames, filenames in os.walk(real_start, topdown=True, followlinks=False):
            if skip_hidden:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                entries = list(dirnames) + [f for f in filenames if not f.startswith(".")]
            else:
                entries = list(dirnames) + list(filenames)
            for entry in entries:
                seen += 1
                if seen > _MAX_WALK_ENTRIES:
                    strict_fail(f"varredura recursiva excedeu {_MAX_WALK_ENTRIES} entradas: aponte um subdiretorio menor", role)
                full = os.path.join(dirpath, entry)
                real = os.path.realpath(full)
                if not _in_roots(real):
                    strict_fail(f"varredura recursiva encontra link fora das raizes ({entry}): {a}", role)
                if _is_tmp_listing(real):
                    strict_fail(f"varredura recursiva alcanca {entry} em /tmp: {a}", role)
                if SENSITIVE_READ_RE.search(full.replace(os.sep, "/")) or SENSITIVE_READ_RE.search(real.replace(os.sep, "/")):
                    strict_fail(f"varredura recursiva alcanca arquivo sensivel ({entry}): aponte um subdiretorio sem credenciais/.git", role)


def reader_check(name, args, ctx, role):
    """Leitor do estrito: conjunto FECHADO de opcoes (strict_allowlist.json), posicionais e varredura recursiva validados."""
    readers = STRICT_TABLE.get("readers")
    if not isinstance(readers, dict):
        strict_fail("strict_allowlist.json ausente ou invalido: leitores negados (falha fechada)", role)
    if name == "find":
        return find_check(args, ctx, role)
    if name == "sed":  # forma unica, validada adiante; so confere os caminhos
        for a in args:
            if not a.startswith("-"):
                _check_path(a, ctx, role)
        return
    spec = readers.get(name)
    if spec is None:
        strict_fail(f"'{name}' sem entrada em strict_allowlist.json (fechado por padrao)", role)
    opts, vals = set(spec.get("opts", [])), set(spec.get("val", []))
    pos, seen_opts, i = [], set(), 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a.startswith("--"):
            base = a.split("=", 1)[0]
            if base not in opts:
                strict_fail(f"opcao '{base}' de {name} fora da lista fechada do estrito", role)
            seen_opts.add(base)
            opt_val = None
            if base in vals:
                if "=" in a:
                    opt_val = a.split("=", 1)[1]
                elif i + 1 < len(args):
                    opt_val = args[i + 1]
                    i += 1
            if base in ("--include", "--glob") and opt_val and SENSITIVE_READ_RE.search(opt_val):
                strict_fail(f"filtro '{base}' aponta para padrao sensivel: {opt_val}", role)
        elif a.startswith("-") and len(a) > 1:
            if spec.get("numeric") and a[1:].isdigit():
                pass
            else:
                cluster = a[1:]
                for k, ch in enumerate(cluster):
                    flag = "-" + ch
                    if flag not in opts:
                        strict_fail(f"opcao '{flag}' de {name} fora da lista fechada do estrito", role)
                    seen_opts.add(flag)
                    if flag in vals:
                        opt_val = cluster[k + 1:] if k < len(cluster) - 1 else (args[i + 1] if i + 1 < len(args) else "")
                        if k == len(cluster) - 1:
                            i += 1
                        if flag == "-g" and opt_val and SENSITIVE_READ_RE.search(opt_val):
                            strict_fail(f"filtro '-g' aponta para padrao sensivel: {opt_val}", role)
                        break
        else:
            pos.append(a)
        i += 1
    if spec.get("max_pos") is not None and len(pos) > spec["max_pos"]:
        strict_fail(f"{name} aceita no maximo {spec['max_pos']} argumento(s) posicional(is)", role)
    for a in pos:
        _check_path(a, ctx, role)
    if name == "ls":
        targets = pos or ["."]
        if not pos:
            _check_path(".", ctx, role)
        if "-R" in seen_opts:
            for t in targets:
                _check_tree(t, ctx, role, skip_hidden=False)
    elif name in ("grep", "egrep", "fgrep", "rg"):
        file_pos = pos if "-e" in seen_opts else pos[1:]
        is_rec = (name == "rg") or ("-r" in seen_opts)
        if is_rec:
            targets = file_pos or ["."]
            if not file_pos:
                _check_path(".", ctx, role)
            for t in targets:
                _check_tree(t, ctx, role, skip_hidden=(name == "rg"))


def find_check(args, ctx, role):
    spec = STRICT_TABLE.get("find", {})
    flags, vals, vpath = set(spec.get("flags", [])), set(spec.get("val", [])), set(spec.get("val_path", []))
    paths, i = [], 0
    while i < len(args) and not args[i].startswith(("-", "!", "(")):
        paths.append(args[i])
        i += 1
    for p in (paths or ["."]):
        _check_path(p, ctx, role)
        _check_tree(p, ctx, role, skip_hidden=False)
    while i < len(args):
        t = args[i]
        if t in flags:
            pass
        elif t in vals or t in vpath:
            i += 1
            if i >= len(args):
                strict_fail(f"find {t} sem valor", role)
            if t in vpath:
                _check_path(args[i], ctx, role)
            elif t in ("-name", "-iname", "-path", "-ipath", "-regex") and SENSITIVE_READ_RE.search(args[i]):
                strict_fail(f"find {t} aponta para padrao sensivel: {args[i]}", role)
        else:
            strict_fail(f"find: '{t}' fora da lista fechada do estrito (sem -exec/-delete/-fprint*/-L)", role)
        i += 1


FACTORY_READ_SUBS = {"show", "board", "stats", "verify-trail", "scope-check"}
# Verificacao local do builder: so o executavel e as opcoes abaixo. Nada de script de package.json (codigo arbitrario),
# nada de watch (trava o agente), nada que grave arquivo fora do que o proprio teste faz.
BUILDER_RUNNERS = {"tsc", "vitest", "jest"}
BUILDER_DENY_OPTS = re.compile(r"^(--watch(all)?|-w|--ui|--open|--outputfile|--outfile|--out-?dir|--declarationdir|"
                               r"--build|-b|--init|--update(snapshot)?|-u|--generateconfig|--reporter-options|--config-loader|"
                               r"--require|-r|--import|--loader|--experimental-loader|--inspect(-brk)?|--api)(=.*)?$", re.I)


def builder_runner_error(argv):
    """None se `argv` for uma verificacao local permitida ao builder; senao a mensagem de recusa."""
    name, args = posixpath.basename(argv[0]), list(argv[1:])
    if name in ("python3", "python"):
        if len(args) >= 2 and args[0] == "-m" and args[1] in ("pytest", "unittest"):
            if any(a in ("-c", "--pdb", "--trace") or a.startswith(("--pdbcls", "-p")) for a in args[2:]):
                return "python -m pytest/unittest sem -c, -p, --pdb ou --trace"
            return None
        return "python do builder so como `python3 -m pytest|unittest ...`"
    if name == "npx":
        while args and args[0] in ("--no-install", "--no", "--offline"):
            args = args[1:]
        if args and args[0] in ("-y", "--yes", "-p", "--package") or not args:
            return "npx do builder sem instalar pacote: use `npx [--no-install] tsc|vitest|jest ...`"
    elif name == "pnpm":
        if not (args and args[0] == "exec"):
            return "pnpm do builder so como `pnpm exec tsc|vitest|jest ...` (scripts do package.json sao codigo arbitrario)"
        args = args[1:]
    else:
        return f"comando '{name}' fora da lista do builder"
    tool, rest = (args[0], args[1:]) if args else ("", [])
    if tool not in BUILDER_RUNNERS:
        return f"executavel '{tool}' fora da lista do builder ({sorted(BUILDER_RUNNERS)})"
    bad = [o for o in rest if BUILDER_DENY_OPTS.match(o)]
    if bad:
        return f"opcao nao permitida ao builder: {bad[0]}"
    if tool == "tsc" and "--noEmit" not in rest:
        return "tsc do builder so com --noEmit"
    if tool == "vitest" and not (rest[:1] == ["run"] or "--run" in rest):
        return "vitest do builder so como `vitest run` ou `vitest --run` (sem watch)"
    return None


BRANCH_WRITE = {"-d", "-D", "-m", "-M", "-c", "-C", "-f", "--force", "--delete", "--move", "--copy", "-u",
                "--set-upstream-to", "--unset-upstream", "--edit-description"}


def strict_fail(msg, role):
    deny(f"[modo estrito, papel '{role}'] {msg}")


def _strict_syntax_check(text, role):
    """O estrito NAO modela escape, comentario, aspas ANSI-C nem expansao de chaves: cada tentativa de modelar deixou um
    contorno (a cada rodada, um novo). Em vez disso, nega essa sintaxe FORA de aspas: '\\' , '#', $'..' / $\"..\" e
    {a,b} / {a..b} dentro de uma palavra. Dentro de aspas tudo segue literal (grep 'a\\.b', jq '{a: .b}', "{a,b}")."""
    q, i, n = None, 0, len(text)
    brace = sep = False  # na palavra corrente: '{' sem aspas / ',' ou '..' sem aspas

    def bad(msg):
        strict_fail(msg + " (nao e permitido fora de aspas no estrito: o guard nao modela esta sintaxe)", role)

    while i < n:
        c = text[i]
        if q == "'":
            if c == "'":
                q = None
        elif q == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                q = None
            elif c == "$" and text[i + 1:i + 2] not in ("", '"', " ", "\t", "\n"):
                bad("expansao de variavel/parametro ($VAR / ${...})")
        elif c == "\\":
            bad("barra invertida (escape)")
        elif c == "#":
            bad("'#' (comentario ou meio de palavra)")
        elif c == "$" and text[i + 1:i + 2] in ("'", '"'):
            bad("aspas $'...' / $\"...\"")
        elif c == "$" and text[i + 1:i + 2] == "{":
            bad("expansao de parametro ${...}")
        elif c == "$" and text[i + 1:i + 2] not in ("", " ", "\t", "\n", ";", "&", "|", "(", ")", "<", ">"):
            bad("expansao de variavel ($VAR)")
        elif c == "[" and text[i + 1:i + 2] == "^":
            bad("glob com negacao [^...] (o guard e o bash expandem de formas diferentes)")
        elif c in "'\"":
            q = c
        elif c in " \t\n;&|()<>":
            if brace and sep:
                bad("expansao de chaves {a,b} / {a..b}")
            brace = sep = False
        else:
            if c == "{":
                brace = True
            elif c == "," or (c == "." and text[i + 1:i + 2] == "."):
                sep = True
        i += 1
    if brace and sep:
        bad("expansao de chaves {a,b} / {a..b}")


def strict_check(segs, ctx, text):
    role = ctx.role
    if "$(" in text or "`" in text:
        strict_fail("substituicao de comando ($(...) ou crase) nao e permitida", role)
    _strict_syntax_check(text, role)
    can_tmp = role in ("pr-review", "integrations")
    cd_seen = any(s["argv"] and posixpath.basename(s["argv"][0]) in ("cd", "pushd", "popd") for s in segs)
    for seg in segs:
        for op, tgt in seg["redirs"]:
            if op == "<&" or (op == ">&" and re.fullmatch(r"\d+|-", tgt)):
                continue
            if op == "<":
                if tgt == "/dev/null":
                    continue
                strict_fail(f"redirecionamento de entrada '< {tgt}' nao permitido: passe o arquivo como argumento", role)
            if op in ("<<", "<<<"):
                if not can_tmp:
                    strict_fail("heredoc nao permitido", role)
                continue
            if tgt == "/dev/null":
                continue
            if can_tmp and op in (">", ">>") and posixpath.normpath(tgt).startswith(("/tmp/", "/var/tmp/")):
                continue
            strict_fail(f"redirecionamento '{op} {tgt}' nao permitido (so /dev/null{'; /tmp para corpo de comentario' if can_tmp else ''})", role)
        argv = seg["argv"]
        if not argv:
            continue
        if re.match(r"^[A-Za-z_]\w*=", argv[0]) or dynamic(argv[0]):
            strict_fail("atribuicao de variavel/comando dinamico nao permitido", role)
        name, args = posixpath.basename(argv[0]), argv[1:]
        if name in READ_CMDS and any(SENSITIVE_READ_RE.search(a) for a in args):
            strict_fail("leitura de arquivo sensivel (.env, chaves, credenciais)", role)
        if name == "cd":
            if len(args) != 1 or args[0].startswith(("-", "~")) or dynamic(args[0]) or OCR_META_RE.search(args[0]):
                strict_fail("cd so com UM caminho literal (sem argumento, '~', '-', variavel ou glob): o guard "
                            "precisa saber para onde o shell vai", role)
            target = pjoin(ctx.cwd or PROJECT, args[0])
            real = os.path.realpath(target)
            if not _in_roots(real):
                strict_fail(f"cd fora das raizes de trabalho (projeto, ../wt, /tmp): {args[0]}", role)
            if _is_tmp_listing(real):
                strict_fail(f"cd para {args[0]} nao e permitido (raiz de /tmp ou sessao claude-*)", role)
            if SENSITIVE_READ_RE.search(real.replace(os.sep, "/")):
                strict_fail(f"cd para diretorio sensivel nao permitido: {args[0]}", role)
            ctx.cwd = Path(target)
            continue
        if name in FILE_READERS or name == "date":
            reader_check(name, args, ctx, role)
        if name in READ_CMDS:
            if name == "sed" and not (len(args) >= 3 and args[0] == "-n" and re.fullmatch(r"\d+(,(\d+|\$))?p", args[1])):
                strict_fail("sed so como `sed -n 'N,Mp' arquivo`", role)
            if name == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fls") for a in args):
                strict_fail("find com acao (-delete/-exec/-fprint) nao permitido", role)
            if name == "jq" and any(re.search(r"\benv\b|\$ENV|input_filename|\$__prog", a) for a in args):
                strict_fail("jq lendo ambiente nao permitido", role)
        elif name == "git":
            strict_git(argv, role, ctx.cwd)
        elif name == "gh":
            strict_gh(argv, role)
        elif name == "ocr":
            strict_ocr(argv, role, ctx.cwd, text, cd_seen)
        elif name == "az":
            t = [a.casefold() for a in args[:3]]
            if not (role == "integrations" and t[:2] == ["boards", "work-item"] and t[2:3] and t[2] in ("create", "show")):
                strict_fail("az so para `az boards work-item create|show` e so no papel integrations", role)
        elif role == "builder" and name in ("npx", "pnpm", "python3", "python") and not (
                name.startswith("python") and any(a.endswith("factory/factory.py") for a in args)):
            err = builder_runner_error(argv)
            if err:
                strict_fail(err, role)
        elif name in ("python3", "python"):
            clean, skip = [], False
            for a in args:
                if skip:
                    skip = False
                elif a == "--actor":
                    skip = True
                else:
                    clean.append(a)
            sub = [a for a in clean if not a.startswith("-")]
            real = pjoin(ctx.cwd or PROJECT, sub[0]) if sub else ""
            if not (real.endswith("/factory/factory.py") and len(sub) >= 2 and sub[1] in FACTORY_READ_SUBS):
                strict_fail("python so para `python3 factory/factory.py <show|board|stats|verify-trail|scope-check>`", role)
        else:
            strict_fail(f"comando '{name}' fora da lista de permissao do papel", role)


OCR_META_RE = re.compile(r"[*?\[\]{}~$`!#\\]")  # o shell expande isto: a checagem literal nao enxerga o resultado


def strict_ocr(argv, role, cwd=None, text="", cd_seen=False):
    """`ocr` (open-code-review) so em modo delegacao e so para pr-review (FF-001): `ocr delegate preview`
    (sem opcoes) e `ocr delegate rule <arquivo>...`. review/scan (modo nativo: chave de modelo e codigo enviado
    a terceiros), config, session e qualquer opcao de saida (--output) ficam negados. O executavel precisa ser
    o nome literal `ocr` (nada de ./ocr, src/ocr: seria um binario vindo do PR revisado) e cada arquivo de `rule`
    precisa resolver (realpath, inclusive symlink) para dentro do projeto e fora de arquivo sensivel."""
    if role != "pr-review":
        strict_fail("ocr so e permitido ao papel pr-review", role)
    if argv[0] != "ocr":
        strict_fail("ocr so pelo nome literal 'ocr' (sem caminho: ./ocr, src/ocr)", role)
    if cd_seen or re.search(r"[()]", text):
        strict_fail("ocr nao pode vir no mesmo comando que cd/pushd/popd ou parenteses: um cd que falha, um subshell "
                    "ou um pipe fazem o cwd do guard divergir do do shell", role)
    args = argv[1:]
    if args[:2] == ["delegate", "preview"] and len(args) == 2:
        return
    if args[:2] == ["delegate", "rule"] and len(args) >= 3:
        proj = os.path.realpath(str(PROJECT))
        for a in args[2:]:
            real = os.path.realpath(os.path.join(str(cwd or PROJECT), a))
            if (a.startswith("-") or a.startswith("/") or ".." in Path(a).parts or dynamic(a) or OCR_META_RE.search(a)
                    or SENSITIVE_READ_RE.search(a) or SENSITIVE_READ_RE.search(real)
                    or not (real == proj or real.startswith(proj + os.sep))):
                strict_fail("ocr delegate rule so aceita caminhos relativos literais dentro do projeto "
                            "(sem opcao, '..', glob/chave/til, symlink para fora ou arquivo sensivel)", role)
        return
    strict_fail("ocr so permite `ocr delegate preview` e `ocr delegate rule <arquivos>`", role)


def _check_strict_git_arg(a, sub, git_cwd, role):
    if ":( " in a or ":(" in a:
        strict_fail("pathspec magic ':(' do git nao permitido no estrito", role)
    parts = [a]
    if not a.startswith("-") and ":" in a:
        segs = a.split(":")
        parts.extend(":".join(segs[k:]) for k in range(1, len(segs)))
    elif "=" in a:
        parts.append(a.split("=", 1)[1])
    for part in parts:
        if not part:
            continue
        norm = posixpath.normpath(fwd(part))
        if SENSITIVE_READ_RE.search(fwd(part)) or SENSITIVE_READ_RE.search(norm):
            strict_fail("leitura de arquivo sensivel via git (.env, chaves, credenciais)", role)
        full = os.path.join(str(git_cwd), part)
        if os.path.lexists(full):
            real = os.path.realpath(full)
            if not _in_roots(real) or SENSITIVE_READ_RE.search(real.replace(os.sep, "/")):
                strict_fail("caminho do git aponta para fora das raizes ou para arquivo sensivel", role)
    if not a.startswith("-") and sub not in ("branch", "tag", "for-each-ref", "show-ref"):
        check_part = a.split(":", 1)[1] if ":" in a else a
        if re.search(r"[*?\[]", check_part):
            strict_fail("glob em caminho/revisao do git nao permitido no estrito: use caminho literal", role)


def strict_git(argv, role, cwd=None):
    git_cwd = Path(cwd or PROJECT)
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] == "-C":
            tgt = argv[i + 1] if i + 1 < len(argv) else ""
            real = os.path.realpath(os.path.join(str(git_cwd), tgt)) if tgt else ""
            if not tgt or tgt.startswith("~") or dynamic(tgt) or OCR_META_RE.search(tgt) or not _in_roots(real) or SENSITIVE_READ_RE.search(real.replace(os.sep, "/")):
                strict_fail("git -C so para repositorios literais dentro do projeto, de ../wt ou de /tmp", role)
            git_cwd = Path(real)
            i += 2
        elif argv[i] in ("--no-pager", "-P", "--no-optional-locks"):
            i += 1
        else:
            strict_fail(f"opcao global do git '{argv[i]}' nao permitida (so -C e --no-pager)", role)
    if not _in_roots(os.path.realpath(str(git_cwd))):
        strict_fail("git fora das raizes de trabalho (projeto, ../wt, /tmp)", role)
    sub, args = (argv[i] if i < len(argv) else ""), argv[i + 1:]
    pos = [a for a in args if not a.startswith("-")]
    if sub not in GIT_READ:
        strict_fail(f"git {sub or '?'} fora da lista de leitura", role)
    if any(a.startswith(("--output", "--ext-diff", "--open-files-in-pager", "-O", "--exec", "--no-index")) for a in args):
        strict_fail("opcao do git que escreve arquivo ou executa programa", role)
    for a in args:
        _check_strict_git_arg(a, sub, git_cwd, role)
    listing = any(a in ("-l", "--list", "--contains", "--merged", "--no-merged") for a in args)
    if sub == "branch" and (any(a in BRANCH_WRITE for a in args) or (pos and not listing)):
        strict_fail("git branch so para listar", role)
    if sub == "tag" and ((pos and not listing) or any(re.fullmatch(r"-[asmfdFu]", a) for a in args)):
        strict_fail("git tag so para listar", role)
    if sub == "remote" and pos and pos[0] not in ("show", "get-url"):
        strict_fail("git remote so para listar/show/get-url", role)
    if sub == "config":
        if not any(a in ("--get", "--get-all") for a in args) or any(a in ("--list", "-l", "--get-regexp") for a in args):
            strict_fail("git config so leitura pontual (--get/--get-all <chave>)", role)
        if any(re.search(r"extraheader|credential|token|secret|password|passwd|insteadof|helper", a, re.I) for a in pos):
            strict_fail("git config de chave sensivel nao permitido", role)
    if sub == "worktree" and (not pos or pos[0] != "list"):
        strict_fail("git worktree so list", role)
    if sub == "reflog" and pos and pos[0] != "show":
        strict_fail("git reflog so show", role)
    if sub == "symbolic-ref" and len(pos) > 1:
        strict_fail("git symbolic-ref so leitura", role)


def strict_gh(argv, role):
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in ("-R", "--repo", "--hostname") else 1
    group = argv[i] if i < len(argv) else ""
    action = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("-") else ""
    if any(t in ("--web", "-w") for t in argv):
        strict_fail("gh --web abre navegador", role)
    if group == "api":
        method, fields, has_input, ep = parse_gh_api(["gh"] + argv[i:])
        write = (method not in (None, "GET")) or (method is None and bool(fields))
        if "graphql" in ep or has_input:
            strict_fail("graphql/--input nao permitidos", role)
        if write and not any(re.fullmatch(p, ep) for p in ROLE_API_WRITE.get(role, [])):
            strict_fail(f"gh api de escrita ({ep or '?'}) nao permitido para este papel", role)
        check_gh_api(["gh"] + argv[i:])
        return
    if (group, action) in GH_READ or (group, action) in GH_ROLE_EXTRA.get(role, set()):
        check_gh_main(argv)
        return
    strict_fail(f"gh {group} {action} fora da lista de permissao do papel", role)


# --------------------------------------------------------------------- main
# formatos procurados com TODOS os argumentos colados. `sk-` fica de fora: colado, um nome comum ('-- sk-fix arquivo')
# vira chave; ele e juntado so por split_sk_key
JOIN_RE = re.compile(STRONG_SECRET_RE.pattern.replace(r"|(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}", ""), STRONG_SECRET_RE.flags)
SK_START_RE = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]*$")
SK_HEAD_RE = re.compile(r"(?<![A-Za-z0-9])sk?$")  # o proprio prefixo 'sk-' partido
# prefixo de provedor, ou corpo com maiuscula E digito: qualquer pedaco continua a chave
SK_CLEAR_RE = re.compile(r"sk-((ant|proj|or|svcacct|admin)-.*|(?=[a-z_0-9]*[A-Z])(?=[A-Za-z_]*[0-9])[A-Za-z0-9_]{8,})")
# `sk-` sozinho ou corpo com digito ou maiuscula: tambem e nome de arquivo ou branch ('sk-feature2')
SK_BODY_RE = re.compile(r"sk-((?=[a-z_]*[A-Z0-9])[A-Za-z0-9_]{8,})?")
SK_LOWER_RE = re.compile(r"sk-[a-z_]{8,}")
SK_KEY_RE = re.compile(r"sk-[A-Za-z0-9_-]{20,}")


def split_sk_key(tokens):
    """Chave `sk-` partida entre argumentos. O quanto se junta depende de o inicio parecer chave ou nome comum.
    Opcao ou caminho encerra a juncao; o teto de 200 caracteres mantem o custo linear."""
    words = []
    for t in tokens:
        if not t:
            continue  # argumento vazio nao separa pedacos
        if words and len(words[-1]) < 200 and SK_HEAD_RE.search(words[-1][-3:]) and "sk-" in words[-1][-2:] + t[:2]:
            words[-1] += t
        else:
            words.append(t)
    for i, word in enumerate(words):
        start = SK_START_RE.search(word[-200:])
        if not start:
            continue
        joined = start.group()
        if SK_CLEAR_RE.fullmatch(joined):
            piece_re = r"[A-Za-z0-9_][A-Za-z0-9_-]*"
        elif SK_BODY_RE.fullmatch(joined):  # pedaco de 8+ ou com digito
            piece_re = r"(?=.{8}|[A-Za-z_-]*[0-9])[A-Za-z0-9_][A-Za-z0-9_-]*"
        elif SK_LOWER_RE.fullmatch(joined):
            piece_re = r"[A-Za-z0-9_]{8,}"
        else:  # nome comum ('sk-fix'): so pedaco longo com digito
            piece_re = r"(?=[A-Za-z_]*[0-9])[A-Za-z0-9_]{8,}"
        j = i + 1
        while j < len(words) and len(joined) < 200 and re.fullmatch(piece_re, words[j]):
            joined += words[j][:200]
            j += 1
        if SK_KEY_RE.match(joined):
            return True
    return False


def analyze(cmd, ctx):
    if ctx.depth > 4:
        deny("aninhamento excessivo de shell")
    text, heredocs = split_heredocs(cmd.replace("\\\n", ""))
    for first, body in heredocs:
        if re.search(r"\b(ba|z|da|k)?sh\b|\bsource\b|\beval\b", first):
            analyze(body, ctx.child())
    try:
        tokens = tokenize(text)
    except ValueError:
        deny("comando nao analisavel (aspas desbalanceadas); reescreva de forma simples")
    if JOIN_RE.search("".join(tokens)) or any(STRONG_SECRET_RE.search(t) for t in tokens) or split_sk_key(tokens):
        deny("segredo detectado no comando")
    # substituicao de processo <(...) / >(...): o shell executa o conteudo e nenhum dos modos o analisa.
    # Vale para o texto INTEIRO, inclusive entre aspas: tentar distinguir 'literal' de 'executavel' com regex
    # e contornavel (ex.: \' fora de aspas). Texto literal com '<(' deve ser reescrito (ex.: arquivo em /tmp).
    if re.search(r"[<>]\(", text):
        deny("substituicao de processo <(...) / >(...) nao e permitida (nem entre aspas): o conteudo nao e analisavel")
    segs = segments(tokens)
    if ctx.strict:
        strict_check(segs, ctx, text)
    else:
        main_check(segs, ctx)


def main():
    inp = read_input(required=True)
    cmd = (inp.get("tool_input") or {}).get("command", "")
    if not isinstance(cmd, str) or not cmd.strip():
        return
    if STRONG_SECRET_RE.search(cmd) or STRONG_SECRET_RE.search(re.sub(r"[\"'\\]", "", cmd)):
        deny("segredo detectado no comando")
    agent_type = inp.get("agent_type") or inp.get("subagent_type") or ""
    strict = (bool(inp.get("agent_id")) and agent_type != "chief-of-staff") or os.environ.get("FACTORY_BASH_MODE") == "strict"
    role = agent_type if agent_type in ("pr-review", "integrations", "builder") else "read"
    cwd = Path(inp["cwd"]) if inp.get("cwd") else Path.cwd()
    analyze(cmd, Ctx(cwd, strict=strict, role=role))
    if "factory.py" in cmd:
        try:
            (factory_home() / ".guard").touch()  # `move build` avisa quando esta marca falta
        except OSError:
            pass


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # falha FECHADA
        print(f"[Software Factory] BLOQUEADO: erro interno do guard ({type(e).__name__}: {e}); falha fechada", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)
