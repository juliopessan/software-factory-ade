"""FF-009: gate merge confere o merge no GitHub; entrega pr exige CI executado."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import factory as F  # noqa: E402
import fake_github  # noqa: E402
from test_factory import Base  # noqa: E402

PR = "https://github.com/o/r/pull/1"
RUN = "https://github.com/o/r/actions/runs/1"
REAL_PR_ON_GITHUB = F.pr_on_github  # capturada antes de qualquer fake


class Review(Base):
    def in_review(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        self.run_cli("move", cid, "qa")
        self.verified(cid)
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        return cid

    def waiting_merge(self, url=PR):
        cid = self.in_review()
        for check in ("ci-pr", "cross-platform"):  # o gate merge exige CI tambem para draft-pr
            self.run_cli("evidence", cid, "--check", check, "--status", "PASS", "--kind", "ci", "--ref", RUN)
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", url), 0)
        self.run_cli("gate", cid, "merge", "suspend")
        return cid

    def waiting_merge_with_stored(self, url):
        """Card antigo: `delivery` ja recusa essa URL, mas o gate tambem precisa recusar a que ja esta gravada."""
        cid = self.waiting_merge()
        card = F.load(cid)
        card["delivery"][-1]["url"] = url
        F.save(card)
        return cid

    def approve(self, cid, by="joana"):
        return self.run_cli("gate", cid, "merge", "approve", "--by", by)

    def err(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            self.assertEqual(self.run_cli(*args), 1)
        return out.getvalue()


class TestMergeProof(Review):
    def refused(self, **campos):
        cid = self.waiting_merge()
        fake_github.install(self, **campos)
        self.assertEqual(self.approve(cid), 1)
        c = F.load(cid)
        self.assertEqual(c["gates"]["merge"], "suspended")
        self.assertNotIn("merge_proof", c)

    def test_open_pr(self):
        self.refused(state="OPEN", mergedBy=None, mergedAt=None)

    def test_closed_pr(self):
        self.refused(state="CLOSED", mergedBy=None, mergedAt=None)

    def test_merged_by_someone_else(self):
        self.refused(by="maria")

    def test_merged_by_bot(self):
        self.refused(mergedBy={"login": "joana", "is_bot": True})

    def test_pr_of_another_card(self):
        self.refused(headRefName="factory/FF-0010")

    def test_similar_ids_do_not_match(self):
        cid = self.waiting_merge()
        for head in (f"factory/{cid}0", f"fix/x{cid}", f"factory/{cid}x", f"fix/{cid}_2", "factory/FF-0011"):
            with self.subTest(head=head):
                fake_github.install(self, headRefName=head)
                self.assertIn("nao e deste card", self.err("gate", cid, "merge", "approve", "--by", "joana"))

    def test_other_branch_of_the_card_is_accepted(self):
        for head in ("fix/{}-r2", "factory/{}-r2"):
            with self.subTest(head=head):
                cid = self.waiting_merge()
                fake_github.install(self, headRefName=head.format(cid))
                self.assertEqual(self.approve(cid), 0)

    def test_fork_is_refused(self):
        cid = self.waiting_merge()
        fake_github.install(self, isCrossRepository=True)
        self.assertIn("fork", self.err("gate", cid, "merge", "approve", "--by", "joana"))

    def test_without_card_branch_shows_the_fetch_command(self):
        cid = self.waiting_merge()
        fake_github.install(self, local=None)
        card = F.load(cid)
        verified = card.pop("verified")  # sem versao verificada: recusa, e a branch ausente nao vira atalho
        F.save(card)
        msg = self.err("gate", cid, "merge", "approve", "--by", "joana")
        self.assertIn("sem a versao verificada", msg)
        self.assertNotIn("git fetch", msg)
        F.save({**card, "verified": verified})  # com ela, a branch apagada nao impede
        self.assertEqual(self.approve(cid), 0)

    def test_missing_or_mistyped_fields_refuse_without_traceback(self):
        cid = self.waiting_merge()
        cases = [{f: None} for f in ("mergedAt", "mergedBy", "headRefName", "headRefOid", "baseRefName",
                                     "isCrossRepository", "commits")]
        cases += [{"mergedBy": "joana"}, {"mergedBy": {"login": 1, "is_bot": False}}, {"headRefName": 1},
                  {"headRefOid": ["x"]}, {"isCrossRepository": "false"}, {"commits": {}},
                  {"commits": ["x"]}, {"commits": [{}]}]
        for case in cases:
            with self.subTest(case=case):
                fake_github.install(self, **case)
                self.assertEqual(self.approve(cid), 1)
                self.assertNotIn("merge_proof", F.load(cid))

    def test_title_does_not_count(self):
        self.refused(headRefName="fix/outra-coisa", title="ajuste [FF-001]")

    def test_pr_of_another_repo_is_refused_before_the_network(self):
        cid = self.waiting_merge_with_stored("https://github.com/outro/r/pull/1")
        fake = fake_github.install(self)
        self.assertIn("repositorio do origin", self.err("gate", cid, "merge", "approve", "--by", "joana"))
        fake.assert_not_called()

    def test_origin_case_does_not_matter(self):
        self.assertEqual(self.approve(self.waiting_merge(url="https://github.com/O/R/pull/1")), 0)

    def redo_review(self, cid):
        self.run_cli("rework", cid, "--reason", "mudar")
        self.run_cli("move", cid, "qa")
        self.verified(cid)
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        self.run_cli("gate", cid, "merge", "suspend")

    def test_delivery_of_previous_round_does_not_approve_new_code(self):
        cid = self.waiting_merge()
        self.assertEqual(self.approve(cid), 0)
        self.redo_review(cid)
        fake = fake_github.install(self)
        self.assertIn("registre de novo", self.err("gate", cid, "merge", "approve", "--by", "joana"))
        fake.assert_not_called()
        c = F.load(cid)
        self.assertEqual((c["gates"]["merge"], len(c["delivery"])), ("suspended", 1))
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "pr", "--url", PR), 1)  # CI roda de novo

    def test_new_code_after_merge_is_refused_with_the_same_url(self):
        for kind in ("draft-pr", "pr"):
            with self.subTest(kind=kind):
                cid = self.waiting_merge()
                self.assertEqual(self.approve(cid), 0)
                self.redo_review(cid)
                for check in ("ci-pr", "cross-platform"):  # rodada nova pede CI de novo
                    self.assertEqual(self.run_cli("evidence", cid, "--check", check, "--status", "PASS",
                                                  "--kind", "ci", "--ref", RUN), 0)
                self.assertEqual(self.run_cli("delivery", cid, "--kind", kind, "--url", PR), 0)
                fake_github.install(self, local="b" * 40)  # commit depois da verificacao
                self.assertIn("codigo posterior a versao verificada",
                              self.err("gate", cid, "merge", "approve", "--by", "joana"))
                c = F.load(cid)
                self.assertEqual(c["gates"]["merge"], "suspended")
                self.assertNotIn("merge_proof", c)
                fake_github.install(self)

    def test_rework_without_new_code_accepts_the_same_pr(self):
        cid = self.waiting_merge()
        self.assertEqual(self.approve(cid), 0)
        self.redo_review(cid)
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", PR), 0)
        for check in ("ci-pr", "cross-platform"):
            self.run_cli("evidence", cid, "--check", check, "--status", "PASS", "--kind", "ci", "--ref", RUN)
        self.assertEqual(self.approve(cid), 0)
        self.assertEqual(F.load(cid)["merge_proof"]["url"], PR)

    def test_done_ignores_delivery_of_previous_round(self):
        cid = self.waiting_merge()
        self.redo_review(cid)
        c = F.load(cid)
        c["gates"].update(merge="approved", release="approved")
        F.save(c)
        self.assertIn("nesta rodada", self.err("move", cid, "done"))

    def test_merged_by_the_person(self):
        cid = self.waiting_merge()
        fake_github.install(self, headRefName=f"factory/{cid}")
        self.assertEqual(self.approve(cid, "@Joana"), 0)
        self.assertEqual(F.load(cid)["merge_proof"],
                         {"url": PR, "by": "joana", "merged_at": "2026-12-22T12:00:00Z", "base": "main",
                          "commit": fake_github.SHA})
        self.run_cli("rework", cid, "--reason", "mudar")
        self.assertNotIn("merge_proof", F.load(cid))

    def test_issue_only_delivery_is_not_a_pr(self):
        cid = self.in_review()
        self.run_cli("delivery", cid, "--kind", "issue", "--url", "https://github.com/o/r/issues/1")
        self.run_cli("gate", cid, "merge", "suspend")
        fake = fake_github.install(self)
        self.assertIn("nenhum PR registrado", self.err("gate", cid, "merge", "approve", "--by", "joana"))
        fake.assert_not_called()

    def test_refuse_does_not_ask_github(self):
        cid = self.waiting_merge()
        fake = fake_github.install(self)
        self.assertEqual(self.run_cli("gate", cid, "merge", "refuse", "--by", "joana"), 0)
        fake.assert_not_called()

    def test_done_checks_old_approval_without_proof(self):
        cid = self.waiting_merge()
        c = F.load(cid)  # aprovado pelo CLI antigo: sem merge_proof
        c["gates"].update(merge="approved", release="approved")
        F.save(c)
        with mock.patch.object(F, "pr_on_github", return_value={"state": "OPEN", "mergedBy": None}):
            self.assertEqual(self.run_cli("move", cid, "done"), 1)
        self.assertEqual(F.load(cid)["column"], "review")
        fake_github.install(self)
        self.assertEqual(self.run_cli("move", cid, "done"), 0)
        self.assertEqual(F.load(cid)["merge_proof"]["url"], PR)


class TestPrOnGithub(Review):
    def call(self, url=PR, which="/usr/bin/gh", **run):
        with mock.patch.object(F.shutil, "which", return_value=which), \
                mock.patch.object(F.subprocess, "run", **run) as fake:
            self.fake_run = fake
            return REAL_PR_ON_GITHUB(url)

    def done(self, rc=0, out=b"{}", err=b""):
        return subprocess.CompletedProcess([], rc, out, err)

    def test_exact_arguments(self):
        body = {"state": "MERGED"}
        self.assertEqual(self.call(PR + "/", return_value=self.done(out=json.dumps(body).encode())), body)
        self.fake_run.assert_called_once_with(
            ["/usr/bin/gh", "pr", "view", PR, "--json", 
             "state,mergedAt,mergedBy,headRefName,headRefOid,baseRefName,isCrossRepository,commits,mergeCommit"],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=30)

    def test_failures_refuse(self):
        cases = ({"which": None}, {"side_effect": subprocess.TimeoutExpired("gh", 30)},
                 {"side_effect": OSError()}, {"return_value": self.done(rc=1, err=b"nope")},
                 {"return_value": self.done(out=b"<html>")}, {"return_value": self.done(out=b"[1]")})
        for case in cases:
            with self.assertRaises(F.FactoryError, msg=case):
                self.call(**case)

    def test_stderr_is_masked_and_cut(self):
        with self.assertRaises(F.FactoryError) as cm:
            self.call(return_value=self.done(rc=1, err=b"token=abc12345xyz " + b"x" * 500))
        self.assertNotIn("abc12345xyz", str(cm.exception))
        self.assertLess(len(str(cm.exception)), 300)

    def test_malicious_url_never_reaches_subprocess(self):
        for url in ("--repo=x", PR + ";x", PR + " --repo=x", PR + "\n", "https://evil.example/o/r/pull/1",
                    "https://github.com.evil.example/o/r/pull/1", "https://github.com/o/../pull/1",
                    "https://github.com/o/./pull/1", "http://github.com/o/r/pull/1", PR + "?a=1"):
            with self.assertRaises(F.FactoryError, msg=url):
                self.call(url)
            self.fake_run.assert_not_called()

    def test_malicious_delivery_is_refused_at_the_gate(self):
        cid = self.waiting_merge_with_stored(PR + ";x")
        with mock.patch.object(F, "pr_on_github", REAL_PR_ON_GITHUB), \
                mock.patch.object(F.subprocess, "run") as fake:
            self.assertEqual(self.approve(cid), 1)
        fake.assert_not_called()

    # reserva pela REST, quando o `gh pr view` falha

    def rest_pr(self, **campos):
        return {"state": "closed", "merged": True, "merged_at": "2026-12-22T12:00:00Z",
                "merged_by": {"login": "joana", "type": "User"}, "merge_commit_sha": "c" * 40,
                "head": {"ref": "factory/FF-001", "sha": fake_github.SHA, "repo": {"id": 7}},
                "base": {"ref": "main", "repo": {"id": 7}}, **campos}

    def rest_runs(self, pr=None, commits=None, view=None):
        """Respostas em ordem: `gh pr view` com 403, o PR e os commits."""
        commits = [{"sha": fake_github.SHA}] if commits is None else commits
        return [view or self.done(rc=1, err=b"HTTP 403"),
                self.done(out=json.dumps(self.rest_pr() if pr is None else pr).encode()),
                self.done(out=json.dumps(commits).encode())]

    def test_rest_arguments_and_translation(self):
        self.assertEqual(self.call(PR + "/", side_effect=self.rest_runs()), {
            "state": "MERGED", "mergedAt": "2026-12-22T12:00:00Z",
            "mergedBy": {"login": "joana", "is_bot": False}, "headRefName": "factory/FF-001",
            "headRefOid": fake_github.SHA, "baseRefName": "main", "isCrossRepository": False,
            "commits": [{"oid": fake_github.SHA}], "mergeCommit": {"oid": "c" * 40}})
        options = {"capture_output": True, "stdin": subprocess.DEVNULL, "timeout": 30}
        api = ["/usr/bin/gh", "api", "--hostname", "github.com", "--method", "GET"]
        self.assertEqual(self.fake_run.call_args_list, [
            mock.call(["/usr/bin/gh", "pr", "view", PR, "--json",
                       "state,mergedAt,mergedBy,headRefName,headRefOid,baseRefName,isCrossRepository,"
                       "commits,mergeCommit"], **options),
            mock.call(api + ["repos/o/r/pulls/1"], **options),
            mock.call(api + ["repos/o/r/pulls/1/commits?per_page=100"], **options)])

    def test_rest_not_merged(self):
        for state in ("open", "closed"):  # fechado sem merge ainda traz merge_commit_sha
            with self.subTest(state=state):
                got = self.call(side_effect=self.rest_runs(self.rest_pr(
                    state=state, merged=False, merged_at=None, merged_by=None)))
                self.assertEqual((got["state"], got["mergedBy"], got["mergedAt"], got["mergeCommit"]),
                                 (state.upper(), None, None, None))

    def test_rest_non_user_is_bot(self):
        for kind in ("Bot", "Organization"):
            got = self.call(side_effect=self.rest_runs(self.rest_pr(merged_by={"login": "joana", "type": kind})))
            self.assertIs(got["mergedBy"]["is_bot"], True, kind)

    def test_rest_fork(self):
        for repo in ({"id": 8}, None):  # None: fork apagado
            head = {"ref": "factory/FF-001", "sha": fake_github.SHA, "repo": repo}
            got = self.call(side_effect=self.rest_runs(self.rest_pr(head=head)))
            self.assertIs(got["isCrossRepository"], True, repo)

    def test_timeout_or_bad_json_in_view_does_not_fall_back(self):
        for first in (subprocess.TimeoutExpired("gh", 30), OSError(), self.done(out=b"<html>")):
            with self.assertRaises(F.FactoryError, msg=first):
                self.call(side_effect=[first])
            self.assertEqual(self.fake_run.call_count, 1)

    def test_rest_failures_refuse(self):
        view, pr, commits = self.rest_runs()
        broken = (subprocess.TimeoutExpired("gh", 30), OSError(), self.done(rc=1, err=b"nope"),
                  self.done(out=b"<html>"), self.done(out=b"null"))
        cases = [[view, b, commits] for b in broken] + [[view, pr, b] for b in broken]
        for key in self.rest_pr():
            body = self.rest_pr()
            del body[key]
            if key != "merge_commit_sha":
                cases.append(self.rest_runs(body))
        good = self.rest_pr()
        head, base = good["head"], good["base"]
        for campos in ({"merged": "true"}, {"merged_at": 1}, {"merged_by": "joana"}, {"merged_by": {"login": "joana"}},
                       {"merged_by": {"login": 1, "type": "User"}}, {"merge_commit_sha": None},
                       {"head": {k: v for k, v in head.items() if k != "repo"}}, {"head": {**head, "repo": {}}},
                       {"head": {**head, "repo": {"id": "7"}}}, {"head": {**head, "sha": None}},
                       {"base": {"ref": "main"}}, {"base": {**base, "repo": None}},
                       {"base": {**base, "repo": {"id": True}}},
                       {"head": {**head, "repo": None}, "base": {"ref": "main", "repo": {}}}):
            cases.append(self.rest_runs(self.rest_pr(**campos)))
        cases += [self.rest_runs(commits=c) for c in ({}, ["x"], [{}], [{"sha": 1}])]
        cases += [self.rest_runs(pr=[1]), self.rest_runs(pr="x")]
        for number, runs in enumerate(cases):
            with self.subTest(number=number, last=runs[-1]):
                with self.assertRaisesRegex(F.FactoryError, "gh pr view falhou.*HTTP 403.*gh api falhou"):
                    self.call(side_effect=runs)

    def test_rest_secrets_are_masked_in_both_errors(self):
        view = self.done(rc=1, err=b"token=abc12345xyz " + b"x" * 500)
        api = self.done(rc=1, err=b"password=def67890uvw " + b"y" * 500)
        with self.assertRaises(F.FactoryError) as cm:
            self.call(side_effect=[view, api])
        msg = str(cm.exception)
        self.assertNotIn("abc12345xyz", msg)
        self.assertNotIn("def67890uvw", msg)
        self.assertEqual(msg.count("[removido]"), 2)
        self.assertLess(len(msg), 300)

    def test_gate_accepts_by_rest_only_the_person_who_merged(self):
        cid = self.waiting_merge()
        fake_github.branch(self)
        real_run = subprocess.run

        def gate(by, kind="User"):
            answers = iter(self.rest_runs(self.rest_pr(
                merged_by={"login": "joana", "type": kind},
                head={"ref": f"factory/{cid}", "sha": fake_github.SHA, "repo": {"id": 7}})))

            def run(args, **kwargs):  # o que nao e gh segue de verdade
                return next(answers) if args[0] == "/usr/bin/gh" else real_run(args, **kwargs)

            with mock.patch.object(F, "pr_on_github", REAL_PR_ON_GITHUB), \
                    mock.patch.object(F.shutil, "which", return_value="/usr/bin/gh"), \
                    mock.patch.object(F.subprocess, "run", side_effect=run):
                out = io.StringIO()
                with contextlib.redirect_stderr(out):
                    return self.approve(cid, by), out.getvalue()

        for args, reason in ((("maria",), "quem mesclou: joana"), (("joana", "Bot"), "nao conta como pessoa")):
            code, msg = gate(*args)
            self.assertEqual(code, 1, args)
            self.assertIn(reason, msg)
            self.assertNotIn("merge_proof", F.load(cid))
        self.assertEqual(gate("joana")[0], 0)
        self.assertEqual(F.load(cid)["merge_proof"]["by"], "joana")


class TestCiBeforeDelivery(Review):
    def deliver(self, cid, kind="pr"):
        return self.run_cli("delivery", cid, "--kind", kind, "--url", PR)

    def ci(self, cid, check="ci-pr", kind="ci"):
        self.assertEqual(self.run_cli("evidence", cid, "--check", check, "--status", "PASS",
                                      "--kind", kind, "--ref", RUN), 0)

    def test_only_not_run_refuses_with_ready_command(self):
        cid = self.in_review()
        msg = self.err("delivery", cid, "--kind", "pr", "--url", PR)
        self.assertIn(f"evidence {cid} --check ci-pr --status PASS --kind ci --ref", msg)
        self.assertEqual(F.load(cid)["delivery"], [])

    def test_read_or_other_check_does_not_count(self):
        cid = self.in_review()
        self.ci(cid, kind="read")
        self.ci(cid, check="lint")
        self.assertEqual(self.deliver(cid), 1)

    def test_previous_round_does_not_count(self):
        cid = self.in_review()
        self.ci(cid)
        self.run_cli("rework", cid, "--reason", "mudar")
        self.run_cli("move", cid, "qa")
        self.verified(cid)
        self.run_cli("move", cid, "review")
        self.assertEqual(self.deliver(cid), 1)

    def test_ci_pr_is_enough_with_product_tests_not_run(self):
        cid = self.in_review()
        self.run_cli("evidence", cid, "--check", "product-tests", "--status", "NOT_RUN")
        self.ci(cid)
        self.assertEqual(self.deliver(cid), 0)

    def test_product_tests_alone_does_not_count(self):
        cid = self.in_review()
        self.ci(cid, check="product-tests")
        self.assertEqual(self.deliver(cid), 1)

    def test_ci_pr_recorded_before_review_does_not_count(self):
        cid = self.ready_approved()
        self.run_cli("move", cid, "build")
        self.run_cli("move", cid, "qa")
        self.ci(cid)
        self.verified(cid)
        self.assertEqual(self.run_cli("move", cid, "review"), 0)
        self.assertEqual(self.deliver(cid), 1)
        self.ci(cid)
        self.ci(cid, check="cross-platform")
        self.assertEqual(self.deliver(cid), 0)

    def test_draft_pr_does_not_need_ci(self):
        self.assertEqual(self.deliver(self.in_review(), "draft-pr"), 0)


class TestOriginRepo(unittest.TestCase):
    """Le o remote com git de verdade, em pasta temporaria."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q")
        patcher = mock.patch.object(F, "REPO", self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def test_accepted_forms(self):
        self.git("remote", "add", "origin", "https://github.com/Dono/repo.x")
        for url in ("https://github.com/Dono/repo.x", "https://github.com/Dono/repo.x.git",
                    "git@github.com:Dono/repo.x", "git@github.com:Dono/repo.x.git",
                    "ssh://git@github.com/Dono/repo.x.git"):
            self.git("remote", "set-url", "origin", url)
            self.assertEqual(F.origin_repo(), "Dono/repo.x", url)

    def test_https_userinfo_is_accepted_and_discarded(self):
        value = "ghs_" + "Falso0" * 6
        self.git("remote", "add", "origin", "https://github.com/Dono/repo.x")
        for userinfo in ("x-access-token:" + value, "usuario", value):
            self.git("remote", "set-url", "origin", "https://" + userinfo + "@github.com/Dono/repo.x.git")
            self.assertEqual(F.origin_repo(), "Dono/repo.x")
        card = {"id": "FF-001", "delivery": [{"kind": "pr", "url": "https://github.com/outro/repo/pull/1"}],
                "verified": "a" * 40}
        with self.assertRaisesRegex(F.FactoryError, "repositorio do origin") as refused:
            F.require_merged(card)
        self.assertIn("(Dono/repo.x)", str(refused.exception))
        self.assertNotIn(value, str(refused.exception))
        for host in ("gitlab.com", "github.com.evil.example"):
            self.git("remote", "set-url", "origin", "https://x-access-token:" + value + "@" + host + "/o/r")
            with self.assertRaises(F.FactoryError) as refused:
                F.origin_repo()
            self.assertNotIn(value, str(refused.exception))

    def test_unreadable_origin_refuses(self):
        with self.assertRaisesRegex(F.FactoryError, "git remote"):
            F.origin_repo()
        self.git("remote", "add", "origin", "https://gitlab.com/o/r.git")
        for url in ("https://gitlab.com/o/r.git", "https://github.com.evil.example/o/r", "/tmp/o/r"):
            self.git("remote", "set-url", "origin", url)
            with self.assertRaises(F.FactoryError, msg=url):
                F.origin_repo()


class TestCardCodeInPr(unittest.TestCase):
    """O commit da branch do card vem de git de verdade; so o GitHub e simulado."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        patcher = mock.patch.object(F, "REPO", self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)
        fake_github.origin(self)
        self.first, self.second = self.commit("um"), self.commit("dois")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, msg):
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def proof(self, head, commits, merge=None, **kwargs):
        body = {"state": "MERGED", "mergedAt": "2026-12-22T12:00:00Z", "mergedBy": {"login": "joana", "is_bot": False},
                "headRefName": "fix/FF-009-r2", "headRefOid": head, "baseRefName": "main",
                "isCrossRepository": False, "commits": [{"oid": c} for c in commits],
                "mergeCommit": {"oid": merge or self.second}}
        card = {"id": "FF-009", "delivery": [{"kind": "pr", "url": PR}],
                "verified": F.card_branch_sha("FF-009")}  # como o move review grava
        with mock.patch.object(F, "pr_on_github", return_value=body):
            return F.require_merged(card, **kwargs)["commit"]

    def test_local_branch_is_the_pr_head(self):
        self.git("branch", "factory/FF-009", self.second)
        self.assertEqual(self.proof(self.second, [self.first, self.second]), self.second)

    def change(self, name):
        (self.repo / name).write_text(name + "\n")
        self.git("add", name)
        return self.commit(name)

    def test_update_branch_with_the_same_content_is_accepted(self):
        self.git("switch", "-q", "-c", "factory/FF-009")
        local = self.change("card.txt")
        self.git("switch", "-q", "main")
        self.change("base.txt")
        self.git("switch", "-q", "-c", "pr", local)
        self.git("merge", "-q", "--no-ff", "main", "-m", "update branch")
        head = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "pr", "-m", "merge do PR")
        self.assertEqual(self.proof(head, [local, head], self.git("rev-parse", "HEAD")), local)

    def test_local_branch_wins_over_the_remote_one(self):
        self.git("update-ref", "refs/remotes/origin/factory/FF-009", self.first)
        self.git("branch", "factory/FF-009", self.second)
        with self.assertRaisesRegex(F.FactoryError, "difere do codigo verificado"):
            self.proof(self.first, [self.first])

    def test_only_remote_branch_is_enough(self):
        self.git("update-ref", "refs/remotes/origin/factory/FF-009", self.first)
        self.assertEqual(self.proof(self.first, [self.first]), self.first)

    def test_no_branch_refuses(self):
        self.git("tag", "factory/FF-009", self.first)  # tag homonima nao e a branch
        with self.assertRaisesRegex(F.FactoryError, "git fetch origin pull/1/head:factory/FF-009"):
            self.proof(self.first, [self.first], exact=True)
        with self.assertRaisesRegex(F.FactoryError, "sem a versao verificada"):
            self.proof(self.first, [self.first])


class TestMoreCredentials(unittest.TestCase):
    URLS = ("https://usuario:abcdef@host.example/x", "https://usuario:abcdef%40z@host.example/x",
            "https://host.example/x?sig=abcdef", "https://host.example/x?X-Amz-Signature=abcdef",
            "https://host.example/x?Signature=abcdef")

    def test_refused_and_masked(self):
        for url in self.URLS:
            with self.subTest(url=url):
                self.assertTrue(F.credential_in_ref(url))
                self.assertIn("[removido]", F.mask_secrets(f"ver {url}"))
                self.assertNotIn("abcdef", F.mask_secrets(f"ver {url}"))

    def test_only_user_and_password_are_masked(self):
        self.assertEqual(F.mask_secrets("em https://token:abc123xyz@host.example/x?page=2 ok"),
                         "em https://[removido]@host.example/x?page=2 ok")

    def test_ordinary_text_is_untouched(self):
        for text in ("https://host.example/x?page=2", "git@github.com:o/r", "ssh://git@github.com/o/r",
                     "joana@exemplo.com", "https://host.example:8080/a@b", "?design=1&sigla=sp"):
            self.assertEqual(F.mask_secrets(text), text)
            self.assertFalse(F.credential_in_ref(text), text)


class TestWikiBlockLines(unittest.TestCase):
    BLOCK = b"<!-- OPENWIKI:START -->\nx\n<!-- OPENWIKI:END -->"

    def test_lines_are_not_glued(self):
        for before, after in ((b"A\n%s\nB\n", b"A\nB\n"), (b"A\r\n%s\r\nB", b"A\r\nB"),
                              (b"A\n%sB", b"A\nB"), (b"A\n\n%s\n\nB", b"A\n\nB"),
                              (b"A\n%s\n", b"A"), (b"%s\nB", b"B")):
            text = before.replace(b"%s", self.BLOCK)
            self.assertEqual(F.WIKI_BLOCK_RE.sub(F._drop_block, text), after, before)


if __name__ == "__main__":
    unittest.main()
