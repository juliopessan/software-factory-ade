"""GitHub simulado para os testes: install troca pr_on_github e as leituras da branch e do worktree do
card (so estas: `branch`); require_merged roda de verdade."""
import re
from unittest import mock

import factory as F

SHA = "a" * 40


def origin(testcase, repo="o/r"):
    """Simula a leitura do remote origin (as URLs de PR dos testes sao de o/r)."""
    patcher = mock.patch.object(F, "origin_repo", return_value=repo)
    patcher.start()
    testcase.addCleanup(patcher.stop)


def branch(testcase, local=SHA, proof=False):
    """Simula a branch do card em `local` (None: nao existe) e o worktree dela limpo. O clone que roda os
    testes pode ter worktree real de FF-001, o id dos testes. Sem `proof`, os criterios contam como provados:
    a trava deles esta em test_proof."""
    if not proof:
        proved = mock.patch.object(F, "proof_gate")
        proved.start()
        testcase.addCleanup(proved.stop)
    real = F.branch_sha

    def sha(name):  # so as branches de card sao simuladas; o resto vai ao git
        return local if re.fullmatch(r"(origin/)?factory/FF-\d+", name) else real(name)

    real_has = F.has_commit

    def has(commit):  # SHA de um caractere repetido e falso e "existe"; o resto vai ao git
        text = str(commit)
        return (len(text) >= 40 and len(set(text)) == 1) or real_has(commit)

    for name, fake in (("branch_sha", {"side_effect": sha}), ("has_commit", {"side_effect": has}),
                       ("worktree_changes", {"return_value": []}),
                       ("off_branch_worktree", {"return_value": None})):
        patcher = mock.patch.object(F, name, **fake)
        patcher.start()
        testcase.addCleanup(patcher.stop)


def install(testcase, by="joana", local=SHA, proof=False, **campos):
    """PR mesclado por `by`, na branch do ultimo card aberto, com a branch do card em `local` (None: nao
    existe). `campos` sobrescreve a resposta. Os SHAs sao falsos, logo SHA diferente conta como outro conteudo
    (a comparacao real esta em test_merged_content_ff014)."""
    content = mock.patch.object(F, "same_change", return_value=False)
    content.start()
    testcase.addCleanup(content.stop)
    branch(testcase, local, proof)

    def answer(url):
        card = max((p.stem for p in F.CARDS.glob("*.json")), default="")
        return {"state": "MERGED", "mergedAt": "2026-12-22T12:00:00Z",
                "mergedBy": {"login": by, "is_bot": False},
                "headRefName": f"factory/{card}", "baseRefName": "main",
                "headRefOid": SHA, "isCrossRepository": False, "commits": [{"oid": SHA}], "mergeCommit": {"oid": "c" * 40}, **campos}

    patcher = mock.patch.object(F, "pr_on_github", side_effect=answer)
    fake = patcher.start()
    testcase.addCleanup(patcher.stop)
    return fake
