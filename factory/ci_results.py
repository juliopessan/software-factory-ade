#!/usr/bin/env python3
"""Resultado de cada teste do CI, pelo nome, num formato unico. Somente biblioteca padrao.

O CI publica o arquivo como artefato e `factory.py prove` o le para provar os criterios do card.
Nome do teste: `<arquivo>::<nome>`; no Vitest o nome junta describe e it com ` > `.

Comandos:
  unittest --start tests --out F          roda a suite (como `python -m unittest discover -v`) e grava F
  vitest   --root . --out F  a.json ...   junta os relatorios do reporter `json` do Vitest em F
"""
import argparse
import difflib
import io
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path, PurePosixPath

ARTIFACT_PREFIX = "test-results-"
FILE_NAME = "results.json"
MAX_BYTES = 50_000_000
STATUSES = ("passed", "failed", "skipped")


def write(path, tests):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"version": 1, "tests": tests}, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------ unittest
class RecordingResult(unittest.TextTestResult):
    """TextTestResult que guarda o resultado de cada teste. Falha de subTest derruba o teste inteiro."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.recorded = {}

    def _record(self, test, status):
        if self.recorded.get(test.id()) != "failed":
            self.recorded[test.id()] = status

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, "passed")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "failed")

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "failed")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._record(test, "skipped")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._record(test, "skipped")  # o comportamento nao foi provado

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._record(test, "failed")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._record(test, "failed")


def python_name(start, test_id):
    """tests + test_a.TestB.test_c -> tests/test_a.py::TestB.test_c; None se nao for um teste (ex.: setUpClass)."""
    parts = test_id.split(".")
    if len(parts) < 3 or " " in test_id or parts[0] == "unittest":
        return None
    return f"{'/'.join([PurePosixPath(start).as_posix(), *parts[:-2]])}.py::{'.'.join(parts[-2:])}"


def run_unittest(start, out):
    suite = unittest.defaultTestLoader.discover(start)
    result = unittest.TextTestRunner(verbosity=2, resultclass=RecordingResult).run(suite)
    named = [(python_name(start, i), s) for i, s in result.recorded.items()]
    write(out, [{"id": n, "status": s} for n, s in named if n])
    return 0 if result.testsRun and result.wasSuccessful() else 1


# -------------------------------------------------------------------- vitest
def from_vitest(report, root):
    root, tests = Path(root).resolve(), []
    for suite in report["testResults"]:
        file = Path(os.path.relpath(suite["name"], root)).as_posix()
        for t in suite["assertionResults"]:
            name = " > ".join([a for a in t["ancestorTitles"] if a] + [t["title"]])
            tests.append({"id": f"{file}::{name}", "status": t["status"] if t["status"] in STATUSES else "skipped"})
    return tests


def merge_vitest(root, out, sources):
    tests, missing = [], []
    for source in sources:
        if Path(source).is_file():
            tests += from_vitest(json.loads(Path(source).read_text(encoding="utf-8")), root)
        else:  # o passo nao chegou a rodar: os testes dele ficam sem prova
            missing.append(source)
    for source in missing:
        print(f"AVISO: sem resultado de {Path(source).name}", file=sys.stderr)
    write(out, tests)
    return 0


# ------------------------------------------------------------------- leitura
def read_artifact(blob):
    """Testes do zip do artefato. ValueError se nao tiver o formato esperado."""
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            if z.getinfo(FILE_NAME).file_size > MAX_BYTES:
                raise ValueError("arquivo grande demais")
            data = json.loads(z.read(FILE_NAME).decode("utf-8"))
        tests = data["tests"]
        if data["version"] != 1 or not isinstance(tests, list) or not all(
                isinstance(t["id"], str) and t["status"] in STATUSES for t in tests):
            raise ValueError("campo invalido")
        return tests
    except (zipfile.BadZipFile, KeyError, TypeError, UnicodeDecodeError) as e:
        raise ValueError(type(e).__name__)


def judge(wanted, tests):
    """(status, motivo) dos testes citados: FAIL se algum falhou, PASS se todos passaram, senao NOT_RUN."""
    problems, failed = [], []
    for name in wanted:
        found = [t["status"] for t in tests if t["id"] == name]
        if "failed" in found:
            failed.append(name)
        elif not found:
            near = difflib.get_close_matches(name, [t["id"] for t in tests], n=1, cutoff=0.6)
            problems.append(f"teste inexistente no CI: {name}" + (f" (parecido: {near[0]})" if near else ""))
        elif len(found) > 1:
            problems.append(f"nome repetido no CI: {name}")
        elif found[0] != "passed":
            problems.append(f"teste pulado: {name}")
    if failed:
        return "FAIL", "falhou: " + "; ".join(failed)
    if problems or not wanted:
        return "NOT_RUN", "; ".join(problems) or "nenhum teste citado"
    return "PASS", "passou: " + "; ".join(wanted)


def main(argv=None):
    p = argparse.ArgumentParser(prog="ci_results")
    sub = p.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("unittest")
    u.add_argument("--start", default="tests")
    u.add_argument("--out", required=True)
    v = sub.add_parser("vitest")
    v.add_argument("--root", default=".")
    v.add_argument("--out", required=True)
    v.add_argument("sources", nargs="+")
    a = p.parse_args(argv)
    return run_unittest(a.start, a.out) if a.cmd == "unittest" else merge_vitest(a.root, a.out, a.sources)


if __name__ == "__main__":
    sys.exit(main())
