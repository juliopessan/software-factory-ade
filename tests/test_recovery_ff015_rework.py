"""FF-015, rework 1: nenhuma orientacao perde trabalho (pasta extra so muda de lugar, switch nao sobrescreve
ignorado, operacao parada nao recebe passo de saida); wt.sh e scope_guard sem caminho cru. Git real em
repositorio temporario."""
import contextlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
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
from test_recovery_ff015 import MARK, SECRET, Trees  # noqa: E402

FORBIDDEN = ("remove", "switch", "renome", "stash", "backup/")


class TestStoppedOperation(Trees):
    """Pasta extra destacada, com commit proprio e uma operacao parada em conflito."""

    def stopped(self, operation, branch_elsewhere):
        self.start()
        if not branch_elsewhere:
            self.git(self.repo, "worktree", "remove", str(self.wt))
        self.git(self.repo, "switch", "-q", "-c", "outra", self.branch_name)
        theirs = [self.commit(self.repo, {"z.py": "outra\n"}, "outra 1"),
                  self.commit(self.repo, {"w.py": "outra\n"}, "outra 2")]
        self.git(self.repo, "switch", "-q", "main")
        extra = self.extra()
        mine = self.commit(extra, {"z.py": "daqui\n"}, "so aqui")
        if operation == "merge":
            args = ("merge", theirs[1])
        elif operation == "revert":
            self.commit(extra, {"z.py": "depois\n"}, "so aqui 2")
            args = ("revert", "--no-edit", mine)
            mine = self.git(extra, "rev-parse", "HEAD").strip()
        elif operation == "am":
            patch = self.tmp / "outra.patch"
            patch.write_bytes(self.run_git(self.repo, "format-patch", "-1", "--stdout", theirs[0]).stdout)
            args = ("am", "--3way", str(patch))
        elif operation == "rebase":
            args = ("rebase", "--merge", theirs[1])
        else:  # cherry-pick e sequencia
            args = ("cherry-pick", *(theirs if operation == "sequence" else theirs[:1]))
        self.assertNotEqual(self.run_git(extra, *args).returncode, 0, operation)
        return extra, mine

    def check(self, operation, branch_elsewhere):
        extra, mine = self.stopped(operation, branch_elsewhere)
        abort = "cherry-pick" if operation == "sequence" else operation
        if operation == "sequence":  # primeiro commit resolvido a mao: sobra so o sequencer
            (extra / "z.py").write_bytes(b"resolvido\n")
            self.git(extra, "add", "z.py")
            self.git(extra, "commit", "-q", "-m", "resolvido")
            mine = self.git(extra, "rev-parse", "HEAD").strip()
        message = self.refused()
        self.assert_safe(message)
        self.assertIn("termine ou aborte", message)
        self.assertIn("repita o comando", message)
        for word in FORBIDDEN:
            self.assertNotIn(word, message.replace(str(extra), ""))

        self.git(extra, abort, "--abort")
        message = self.refused()
        self.assertNotIn("termine ou aborte", message)
        backup = f"backup/{self.cid}-{mine[:12]}"
        exit_word = "worktree move" if branch_elsewhere else "switch"
        self.assertLess(message.index(backup), message.index(exit_word))
        self.run_message(message)
        self.assertEqual(self.rev(backup), mine)
        F.require_clean_worktree(self.cid)

    def test_merge_with_the_branch_elsewhere(self):
        self.check("merge", True)

    def test_merge_without_it(self):
        self.check("merge", False)

    def test_cherry_pick_with_the_branch_elsewhere(self):
        self.check("cherry-pick", True)

    def test_cherry_pick_without_it(self):
        self.check("cherry-pick", False)

    def test_revert_with_the_branch_elsewhere(self):
        self.check("revert", True)

    def test_revert_without_it(self):
        self.check("revert", False)

    def test_between_commits_of_a_sequence(self):
        self.check("sequence", True)

    def test_am(self):
        self.check("am", True)


MARKERS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "sequencer")


class TestResolvedButNotFinished(Trees):
    """Conflito resolvido e adicionado, operacao nao concluida: nao ha entrada nao mesclada, so o marcador."""

    stopped = TestStoppedOperation.stopped

    def check(self, operation, marker, tolerated=()):
        extra, _ = self.stopped(operation, True)
        (extra / "z.py").write_bytes(b"resolvido\n")
        self.git(extra, "add", "z.py")
        self.assertEqual(self.git(extra, "ls-files", "-u"), "")
        gitdir = F.worktree_gitdir(str(extra))
        present = {name for name in MARKERS if (gitdir / name).exists()}
        self.assertIn(marker, present)
        self.assertEqual(present - {marker, *tolerated}, set())
        message = self.refused()
        self.assert_safe(message)
        self.assertIn("termine ou aborte", message)
        self.assertIn("repita o comando", message)
        self.assertEqual(commands(message), [])
        for word in FORBIDDEN:
            self.assertNotIn(word, message.replace(str(extra), "").replace(str(self.wt), ""))

    def test_merge(self):
        self.check("merge", "MERGE_HEAD")

    def test_cherry_pick_of_one_commit(self):
        self.check("cherry-pick", "CHERRY_PICK_HEAD")

    def test_revert_of_one_commit(self):
        self.check("revert", "REVERT_HEAD")

    def test_rebase_with_the_merge_backend(self):
        # ha versoes do git que gravam tambem CHERRY_PICK_HEAD; o isolamento fica no teste direto abaixo
        self.check("rebase", "rebase-merge", tolerated=("CHERRY_PICK_HEAD",))

    def test_am(self):
        self.check("am", "rebase-apply")

    def test_each_marker_alone_is_enough(self):
        self.start()
        gitdir = F.worktree_gitdir(str(self.wt))
        self.assertFalse(F.in_progress(str(self.wt)))
        for name in MARKERS:
            with self.subTest(marker=name):
                marker = gitdir / name
                if name.endswith("_HEAD"):
                    marker.write_bytes(self.git(self.wt, "rev-parse", "HEAD").encode())
                else:
                    marker.mkdir()
                try:
                    self.assertTrue(F.in_progress(str(self.wt)))
                finally:
                    marker.unlink() if marker.is_file() else marker.rmdir()
                self.assertFalse(F.in_progress(str(self.wt)))


def commands(message):
    """Os comandos git entre crases, ja separados em argumentos; `git worktree list` e so explicacao."""
    return [shlex.split(c) for c in re.findall(r"`([^`]+)`", message)
            if c.startswith("git ") and c != "git worktree list"]


def ignore(repo, patterns):
    (repo / ".git" / "info" / "exclude").write_text(patterns, encoding="utf-8")


class TestMoveTheExtraFolder(Trees):
    """A branch esta em checkout em `self.wt`; a pasta extra so muda de lugar."""

    def dirty_extra(self, name=None):
        self.start()
        extra = self.extra(name)
        sha = self.own_commit(extra)
        ignore(self.repo, "*.env\n")
        files = {"novo.py": "novo\n", "a.py": "modificado\n", "local.env": "ignorado\n"}
        for path, text in files.items():
            (extra / path).write_bytes(text.encode())
        return extra, sha, files

    def assert_moved(self, dest, sha, files):
        for path, text in files.items():
            self.assertEqual((dest / path).read_bytes(), text.encode(), path)
        self.assertEqual(self.git(dest, "rev-parse", "HEAD").strip(), sha)
        self.assertIn(sha, self.git(dest, "log", "-g", "--format=%H", "HEAD"))
        F.require_clean_worktree(self.cid)

    def test_everything_survives_and_the_check_passes(self):
        extra, sha, files = self.dirty_extra()
        message = self.refused()
        for word in ("worktree remove", "stash"):
            self.assertNotIn(word, message)
        self.assertIn("nada e apagado", message)
        self.assertLess(message.index(f"backup/{self.cid}-{sha[:12]}"), message.index("worktree move"))
        self.run_message(message)
        self.assertFalse(extra.exists())
        self.assertEqual(self.rev(f"backup/{self.cid}-{sha[:12]}"), sha)
        self.assert_moved(Path(f"{extra}-extra"), sha, files)

    def test_taken_destinations_are_numbered(self):
        extra, sha, files = self.dirty_extra()
        folder = Path(f"{extra}-extra")  # pasta que ja existe: mover para ela poria uma dentro da outra
        folder.mkdir()
        gone = Path(f"{extra}-extra-2")  # registro de worktree com a pasta apagada
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(gone), "main")
        shutil.rmtree(gone)
        self.run_message(self.refused())
        self.assertEqual(list(folder.iterdir()), [])
        self.assert_moved(Path(f"{extra}-extra-3"), sha, files)

    def test_locked(self):
        extra, sha, files = self.dirty_extra()
        self.git(self.repo, "worktree", "lock", str(extra))
        message = self.refused()
        self.assertLess(message.index("worktree unlock"), message.index("worktree move"))
        self.run_message(message)
        self.assert_moved(Path(f"{extra}-extra"), sha, files)

    def test_credential_in_the_path(self):
        extra, sha, files = self.dirty_extra(f"token={SECRET} {self.cid}")
        message = self.refused()
        self.assert_safe(message)
        self.assertIn("nos dois argumentos", message)
        move = next(c for c in commands(message) if c[1:3] == ["worktree", "move"])
        self.assertEqual(move[3:], [MARK, f"{MARK}-extra"])
        for command in commands(message):  # colado sem trocar, o move falha sem efeito
            if command == move:
                self.assertNotEqual(self.run_git(self.repo, *command[1:]).returncode, 0)
                self.assertTrue(extra.exists())
            self.git(self.repo, *[part.replace(MARK, str(extra)) for part in command[1:]])
        self.assert_moved(Path(f"{extra}-extra"), sha, files)


class TestIgnoredFileTrackedByTheBranch(Trees):
    """A branch do card rastreia `.env`; a pasta tem um `.env` proprio, ignorado."""

    def assert_refused_and_kept(self, command, tree):
        r = self.run_git(self.repo, *command[1:])
        self.assertNotEqual(r.returncode, 0, command)
        self.assertEqual((tree / ".env").read_bytes(), b"so local\n")

    def test_switch_of_the_extra_folder(self):
        self.start()
        self.commit(self.wt, {".env": "da branch\n"}, "rastreia .env")
        self.git(self.repo, "worktree", "remove", str(self.wt))
        extra = self.tmp / f"copia de {self.cid}"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(extra), "main")
        ignore(self.repo, "*.env\n")
        (extra / ".env").write_bytes(b"so local\n")
        switch = commands(self.refused())[-1]
        self.assertIn("switch", switch)
        self.assert_refused_and_kept(switch, extra)

    def test_align_steps(self):
        self.start()
        self.publish(extra={".env": "do PR\n"})
        ignore(self.repo, "*.env\n")
        (self.wt / ".env").write_bytes(b"so local\n")
        *before, switch = commands(F.align_steps(self.cid, "1"))
        for command in before:
            self.git(self.repo, *command[1:])
        self.assert_refused_and_kept(switch, self.wt)


class TestBackupSource(Trees):
    def test_tag_named_as_the_short_sha_does_not_fool_the_backup(self):
        self.start()
        extra = self.extra()
        sha = self.own_commit(extra)
        self.git(self.repo, "tag", sha[:12], "main")
        self.run_message(self.refused())
        self.assertEqual(self.rev(f"refs/heads/backup/{self.cid}-{sha[:12]}"), sha)


class TestStashPopConflict(Trees):
    """`stash pop` em conflito: entradas nao mescladas e nenhum marcador de operacao."""

    def pop_conflict(self, tree):
        (tree / "a.py").write_bytes(b"guardado\n")
        self.git(tree, "stash", "push", "-q")
        sha = self.commit(tree, {"a.py": "outro\n"}, "outro")
        self.assertNotEqual(self.run_git(tree, "stash", "pop").returncode, 0)
        return sha

    def resolve(self, tree):
        (tree / "a.py").write_bytes(b"resolvido\n")
        self.git(tree, "add", "a.py")

    def assert_only_finish(self, message):
        self.assertIn("resolva os conflitos", message)
        self.assertIn("repita o comando", message)
        self.assertEqual(commands(message), [])
        for word in ("stash", "wiki-clean", "rework", "backup/"):
            self.assertNotIn(word, message.partition("termine ou aborte")[2])

    def test_in_the_extra_folder(self):
        self.start()
        extra = self.extra()
        sha = self.pop_conflict(extra)
        self.assert_only_finish(self.refused())
        self.resolve(extra)
        self.run_message(self.refused())
        self.assertEqual((Path(f"{extra}-extra") / "a.py").read_bytes(), b"resolvido\n")
        self.assertEqual(self.rev(f"backup/{self.cid}-{sha[:12]}"), sha)
        F.require_clean_worktree(self.cid)

    def test_on_the_card_branch(self):
        self.start()
        self.pop_conflict(self.wt)
        for stage in (None, "qa", "review", "blocked"):
            with self.subTest(stage=stage):
                self.assert_only_finish(self.refused(stage))
        self.resolve(self.wt)
        card = {"id": self.cid, "attempts": 0}
        with mock.patch.object(F, "load", return_value=card):
            self.assertIn("stash push -u", self.refused())

    def test_stopped_merge_on_the_card_branch(self):
        self.start()
        self.commit(self.repo, {"a.py": "main\n"}, "main andou")
        self.assertNotEqual(self.run_git(self.wt, "merge", "main").returncode, 0)
        for resolved in (False, True):
            if resolved:  # sem commit o merge segue parado: `stash push` o encerraria
                self.resolve(self.wt)
            with mock.patch.object(F, "load", side_effect=AssertionError("nao precisa do card")):
                for stage in (None, "qa", "review", "blocked"):
                    with self.subTest(stage=stage, resolved=resolved):
                        self.assert_only_finish(self.refused(stage))
        self.git(self.wt, "rev-parse", "--verify", "MERGE_HEAD")


class TestNeverRemovesAnExistingFolder(Trees):
    def extra_dirty(self):
        extra = self.extra()
        self.own_commit(extra)
        ignore(self.repo, "*.env\n")
        (extra / "local.env").write_bytes(b"x")
        (extra / "solto").write_bytes(b"x")
        return extra

    def locked(self):
        self.git(self.repo, "worktree", "lock", str(self.extra_dirty()))

    def without_the_card_worktree(self):
        self.git(self.repo, "worktree", "remove", str(self.wt))
        self.extra_dirty()

    def gone(self, lock=False):
        if lock:
            self.git(self.repo, "worktree", "lock", str(self.wt))
        shutil.rmtree(self.wt)
        self.extra_dirty()

    def gone_locked(self):
        self.gone(lock=True)

    def pending(self):
        (self.wt / "solto").write_bytes(b"x")

    def test_no_message_removes_an_existing_folder(self):
        removes = 0
        for state in (self.extra_dirty, self.locked, self.without_the_card_worktree, self.gone, self.gone_locked,
                      self.pending):
            self.setUp()
            self.start()
            state()
            messages = [self.refused(stage) for stage in (None, "review", "blocked")]
            messages.append(F.align_steps(self.cid, "1"))
            for message in messages:
                for command in commands(message):
                    if command[1:3] == ["worktree", "remove"]:
                        removes += 1
                        with self.subTest(state=state.__name__, message=message):
                            self.assertFalse(Path(command[-1]).exists())
        self.assertGreater(removes, 0)  # o caso da pasta apagada passou por aqui


class TestScopeGuardInternalError(Trees):
    def test_only_the_type_of_the_exception_goes_out(self):
        self.start()
        home = self.tmp / f"token={SECRET}"
        (home / "cards" / f"{self.cid}.json").mkdir(parents=True)  # ler uma pasta falha citando o caminho
        inp = {"tool_name": "Write", "cwd": str(self.wt), "tool_input": {"file_path": str(self.wt / "a.py")}}
        env = dict(os.environ, FACTORY_HOME=str(home), CLAUDE_PROJECT_DIR=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, str(ROOT / ".claude" / "hooks" / "scope_guard.py")],
                           input=json.dumps(inp), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("erro interno do guard", r.stderr)
        self.assertNotIn(SECRET, r.stderr)


@unittest.skipIf(os.name == "nt", "wt.sh: coberto em macOS e Linux")
class TestWtShPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "FACTORY_"))}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")

    def repo_in(self, folder):
        repo = self.tmp / folder / "loja"
        repo.mkdir(parents=True)
        (repo / "factory").mkdir()
        for name in ("factory.py", "ci_identify.py", "ci_results.py", "wt.sh", "config.json"):
            shutil.copy(ROOT / "factory" / name, repo / "factory" / name)
        (repo / "factory" / "cards").mkdir()
        (repo / "factory" / "cards" / "FF-900.json").write_text(json.dumps(
            {"id": "FF-900", "column": "ready", "title": "t", "slices": [], "evidence": [], "gates": {},
             "delivery": [], "attempts": 0}), encoding="utf-8")
        for args in (("init", "-q"), ("symbolic-ref", "HEAD", "refs/heads/main"), ("add", "-A"),
                     ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")):
            subprocess.run(["git", "-C", str(repo), *args], env=self.env, check=True, capture_output=True)
        return repo

    def wt(self, repo, *args):
        return subprocess.run(["bash", str(repo / "factory" / "wt.sh"), *args], cwd=repo, env=self.env,
                              capture_output=True, text=True, timeout=60)

    def cycle(self, folder):
        """add, add repetido, rm recusado pelo git (pasta suja) e rm."""
        repo = self.repo_in(folder)
        dest = repo.parent / "wt" / "loja-FF-900"
        results = [self.wt(repo, "add", "FF-900", "main"), self.wt(repo, "add", "FF-900", "main")]
        (dest / "solto").write_bytes(b"x")
        results.append(self.wt(repo, "rm", "FF-900"))
        (dest / "solto").unlink()
        results.append(self.wt(repo, "rm", "FF-900"))
        self.assertEqual([r.returncode for r in results], [0, 3, 128, 0], [r.stderr for r in results])
        self.assertFalse(dest.exists())
        return dest, results

    def test_common_path_is_unchanged(self):
        dest, (added, again, dirty, removed) = self.cycle("comum com espaco e acentuacao \u00e7")
        self.assertEqual(added.stdout.splitlines()[-1], str(dest))
        self.assertIn(f"ja existe: {dest} (nada foi criado)", again.stderr)
        self.assertIn(f"'{dest}' contains modified or untracked files", dirty.stderr)
        self.assertEqual(removed.stdout, f"removido: {dest}\n")

    def check_hidden(self, folder, raw):
        _, results = self.cycle(folder)
        for r in results:
            with self.subTest(args=r.args[2:]):
                out = r.stdout + r.stderr
                self.assertNotIn(raw, out)
                self.assertEqual([c for c in out if c != "\n" and not c.isprintable()], [])
        self.assertIn("ja existe: ", results[1].stderr)
        self.assertIn("removido: ", results[3].stdout)

    def test_credential_in_the_folder(self):
        self.check_hidden(f"token={SECRET}", SECRET)

    def check_failed_add(self, repo, code, explanation):
        """O `add` falha no comando que cita o caminho: codigo do comando, stderr explicado e sem o valor."""
        self.env["LC_ALL"] = "C"
        r = self.wt(repo, "add", "FF-900", "main")
        self.assertEqual(r.returncode, code, r.stderr)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertIn(explanation, r.stderr)

    def folder_without_write(self):
        """Repositorio em que o proprio `git worktree add` falha, depois de criar a branch, citando o caminho."""
        if os.geteuid() == 0:
            self.skipTest("root escreve em pasta sem permissao")
        repo = self.repo_in(f"token={SECRET}")
        parent = repo.parent / "wt"
        parent.mkdir()
        parent.chmod(0o500)
        self.addCleanup(parent.chmod, 0o700)
        return repo

    def file_in_place_of_the_folder(self):
        repo = self.repo_in(f"token={SECRET}")
        (repo.parent / "wt").write_bytes(b"arquivo no lugar da pasta")
        return repo

    def test_git_worktree_add_failure_is_masked(self):
        self.check_failed_add(self.folder_without_write(), 128, "fatal: ")

    def test_mkdir_failure_is_masked(self):
        self.check_failed_add(self.file_in_place_of_the_folder(), 1, "mkdir: ")

    def test_git_reason_on_the_same_line_as_the_path_survives(self):
        self.check_failed_add(self.folder_without_write(), 128, "Permission denied")

    def test_mkdir_reason_on_the_same_line_as_the_path_survives(self):
        # o texto do mkdir muda com a plataforma: um falso cita o caminho e um motivo fixo na mesma linha
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        script = bin_dir / "mkdir"
        script.write_text('#!/bin/sh\nfor a in "$@"; do p="$a"; done\n'
                          'printf \'mkdir: %s: motivo fixo\\n\' "$p" >&2\nexit 1\n', encoding="utf-8")
        script.chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"
        self.check_failed_add(self.repo_in(f"token={SECRET}"), 1, ": motivo fixo")

    def test_control_character_in_the_folder(self):
        self.check_hidden("com\x1b[2Jcontrole", "\x1b")

    def test_newline_in_the_folder(self):
        self.check_hidden("com\nquebra", "com\nquebra")

    def test_broken_mask_omits_the_path_and_keeps_the_result(self):
        repo = self.repo_in(f"token={SECRET}")
        with (repo / "factory" / "factory.py").open("a", encoding="utf-8") as f:
            f.write("\n\ndef pending_name(name):\n    raise ValueError('x')\n")
        # o show do card roda o factory.py como script: a definicao no fim dele nao chega a ser chamada
        added, again = self.wt(repo, "add", "FF-900", "main"), self.wt(repo, "add", "FF-900", "main")
        removed = self.wt(repo, "rm", "FF-900")
        self.assertEqual([added.returncode, again.returncode, removed.returncode], [0, 3, 0],
                         [added.stderr, again.stderr, removed.stderr])
        for r in (added, again, removed):
            self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertIn("ja existe (nada foi criado)", again.stderr)
        self.assertEqual(removed.stdout, "removido\n")

    def git_out(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], env=self.env, check=True, capture_output=True,
                              text=True).stdout

    def has_branch(self, repo):
        return bool(self.git_out(repo, "branch", "--list", "factory/FF-900").strip())

    def commit_in(self, tree, name):
        (tree / name).write_bytes(b"x")
        self.git_out(tree, "add", name)
        self.git_out(tree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name)
        return self.git_out(tree, "rev-parse", "HEAD").strip()

    def follow(self, repo, message):
        """Roda, na ordem, os comandos da mensagem (marcador trocado pela pasta do worktree)."""
        dest = str(repo.parent / "wt" / "loja-FF-900")
        found = commands(message)
        self.assertTrue(found, message)
        for command in found:
            self.git_out(repo, *[part.replace(MARK, dest) for part in command[1:]])

    def refused_add(self, repo):
        r = self.wt(repo, "add", "FF-900", "main")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertNotIn("--force", r.stderr)
        return r.stderr

    def assert_on_the_branch(self, repo, sha=None):
        dest = repo.parent / "wt" / "loja-FF-900"
        self.assertEqual(self.git_out(dest, "symbolic-ref", "HEAD").strip(), "refs/heads/factory/FF-900")
        if sha:
            self.assertEqual(self.git_out(dest, "rev-parse", "HEAD").strip(), sha)

    def deleted_folder(self, folder, *add):
        repo = self.repo_in(folder)
        dest = repo.parent / "wt" / "loja-FF-900"
        self.git_out(repo, "worktree", "add", "-q", *add, str(dest), "main")
        return repo, dest

    def check_deleted_without_branch(self, folder, lock=False):
        repo, dest = self.deleted_folder(folder, "--detach")
        if lock:
            self.git_out(repo, "worktree", "lock", str(dest))
        shutil.rmtree(dest)
        message = self.refused_add(repo)
        self.assertIn("nada foi criado", message)
        self.assertFalse(self.has_branch(repo))
        self.assertNotIn("git branch backup/", message)
        self.follow(repo, message)
        r = self.wt(repo, "add", "FF-900", "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_on_the_branch(repo)

    def test_deleted_folder_still_registered(self):
        self.check_deleted_without_branch("comum")

    def test_deleted_folder_still_registered_and_locked(self):
        self.check_deleted_without_branch("travado", lock=True)

    def test_deleted_folder_with_a_credential_in_the_path(self):
        self.check_deleted_without_branch(f"token={SECRET}")

    def test_commit_only_in_the_deleted_detached_folder_is_kept(self):
        repo, dest = self.deleted_folder("destacado", "--detach")
        sha = self.commit_in(dest, "so_aqui")
        shutil.rmtree(dest)
        self.follow(repo, self.refused_add(repo))
        self.assertEqual(self.git_out(repo, "rev-parse", f"backup/FF-900-{sha[:12]}").strip(), sha)

    def check_existing_branch(self, folder, lock=False):
        repo, dest = self.deleted_folder(folder, "-b", "factory/FF-900")
        sha = self.commit_in(dest, "do_card")
        if lock:
            self.git_out(repo, "worktree", "lock", str(dest))
        shutil.rmtree(dest)
        message = self.refused_add(repo)
        self.assertIn("a branch factory/FF-900 ja existe neste clone", message)
        self.follow(repo, message)
        self.assert_on_the_branch(repo, sha)

    def test_existing_branch_with_the_folder_deleted(self):
        self.check_existing_branch("comum")

    def test_existing_branch_with_the_folder_deleted_and_locked(self):
        self.check_existing_branch("travado", lock=True)

    def test_existing_branch_with_a_credential_in_the_path(self):
        self.check_existing_branch(f"token={SECRET}")

    def test_existing_branch_without_a_worktree(self):
        repo = self.repo_in("sem worktree")
        self.git_out(repo, "branch", "factory/FF-900")
        self.follow(repo, self.refused_add(repo))
        self.assert_on_the_branch(repo)

    def test_existing_branch_checked_out_elsewhere(self):
        repo = self.repo_in("noutra")
        other = self.tmp / "outra pasta"
        self.git_out(repo, "worktree", "add", "-q", "-b", "factory/FF-900", str(other), "main")
        message = self.refused_add(repo)
        self.assertIn(f"ja esta em checkout em {other}", message)
        self.assertEqual(commands(message), [])

    def test_failed_add_keeps_the_branch_and_says_how_to_go_on(self):
        repo = self.folder_without_write()
        r = self.wt(repo, "add", "FF-900", "main")
        self.assertEqual(r.returncode, 128, r.stderr)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertTrue(self.has_branch(repo))
        self.assertIn("a branch factory/FF-900 ficou criada", r.stderr)
        self.assertNotIn("nada foi criado", r.stderr)
        (repo.parent / "wt").chmod(0o700)
        self.follow(repo, r.stderr)
        self.assert_on_the_branch(repo)

    def test_broken_mask_still_refuses_the_deleted_folder(self):
        repo, dest = self.deleted_folder(f"token={SECRET}", "--detach")
        shutil.rmtree(dest)
        with (repo / "factory" / "factory.py").open("a", encoding="utf-8") as f:
            f.write("\n\ndef pending_name(name):\n    raise ValueError('x')\n")
        self.assertIn("orientacao omitida", self.refused_add(repo))
        self.assertFalse(self.has_branch(repo))

    def fake_add(self, text):
        """git no PATH que so falha no `worktree add`, com `text` no stderr; o resto e o git de verdade."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        error = self.tmp / "erro"
        error.write_bytes(text.encode("utf-8"))
        script = bin_dir / "git"
        script.write_text("#!/bin/sh\nw=\nfor a in \"$@\"; do\n"
                          f"  if [ \"$w$a\" = 1add ]; then cat {shlex.quote(str(error))} >&2; exit 128; fi\n"
                          "  if [ \"$a\" = worktree ]; then w=1; else w=; fi\ndone\n"
                          f"exec {shlex.quote(shutil.which('git'))} \"$@\"\n", encoding="utf-8")
        script.chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"

    def test_relative_and_quoted_paths_do_not_leak(self):
        folder = f"token=\n{SECRET}"
        repo = self.repo_in(folder)
        full = f"{self.tmp}/{folder}/wt/loja-FF-900"
        self.fake_add(f"fatal: '{folder}/wt/loja-FF-900': motivo relativo\n"
                      f"fatal: '{full}': motivo inteiro\n"
                      f"fatal: \"{full}\": entre aspas do git\n".replace(f"\"{full}\"", json.dumps(full)) +
                      f"mkdir: cannot create directory '{self.tmp}/token='$'\\n''{SECRET}/wt': aspas do shell\n"
                      "remote: senha=zzz99999 fora dos caminhos\n"
                      "remote: https://u:pw123456@example.com/r.git\n"
                      "marcador \u27e60\u27e7 que ja estava no texto\n")
        r = self.wt(repo, "add", "FF-900", "main")
        self.assertEqual(r.returncode, 128, r.stderr)
        for raw in (SECRET, "zzz99999", "pw123456"):
            self.assertNotIn(raw, r.stdout + r.stderr)
        for kept in ("motivo relativo", "motivo inteiro", "marcador \u27e60\u27e7 que ja estava no texto"):
            self.assertIn(kept, r.stderr)


class TestScopeGuardSlice(Trees):
    """Arquivo com credencial no nome, dentro do worktree e fora da fatia."""

    def deny(self):
        hooks = ROOT / ".claude" / "hooks"
        sys.path.insert(0, str(hooks))
        self.addCleanup(sys.path.remove, str(hooks))
        spec = importlib.util.spec_from_file_location("scope_guard_ff015_slice", hooks / "scope_guard.py")
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        inp = {"tool_name": "Write", "cwd": str(self.wt),
               "tool_input": {"file_path": str(self.wt / f"token={SECRET}.txt")}}
        err = io.StringIO()
        with mock.patch.object(guard, "read_input", return_value=inp), contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as ctx:
            guard.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertNotIn(SECRET, err.getvalue())
        return err.getvalue()

    def setUp(self):
        super().setUp()
        self.start()
        home = self.tmp / "estado"
        (home / "cards").mkdir(parents=True)
        (home / "cards" / f"{self.cid}.json").write_text(json.dumps(
            {"id": self.cid, "column": "build", "slices": [{"owner": "backend", "paths": ["src/"]}]}),
            encoding="utf-8")
        env = mock.patch.dict(os.environ, {"FACTORY_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)

    def test_the_path_is_masked_and_the_reason_stays(self):
        message = self.deny()
        self.assertIn("[removido] (fora das fatias). Fatias permitidas", message)

    def test_blocks_the_same_with_a_broken_mask(self):
        with mock.patch.object(F, "pending_name", side_effect=ValueError("x")):
            self.assertIn("destino recusado. Fatias permitidas", self.deny())


if __name__ == "__main__":
    unittest.main()
