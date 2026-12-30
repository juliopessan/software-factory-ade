#!/usr/bin/env python3
"""Resultado de cada teste do CI, pelo nome, num formato unico. Somente biblioteca padrao.

Sai no log do job, compactado, e `factory.py prove` o le para provar os criterios do card. No log e nao em
artefato: baixar artefato passa pelo armazenamento do Azure, que a rede das sessoes de nuvem bloqueia.
Nome do teste: `<arquivo>::<nome>`; no Vitest o nome junta describe e it com ` > `.

Comandos:
  unittest --start tests          roda a suite (como `python -m unittest discover -v`) e publica
  vitest   --root .  a.json ...   junta os relatorios do reporter `json` do Vitest e publica
"""
import argparse
import base64
import binascii
import difflib
import json
import os
import re
import sys
import unittest
import zlib
from pathlib import Path, PurePosixPath

LINE_RE = re.compile(r"\btest-results:v1:(\d+)/(\d+):([A-Za-z0-9+/=]+)\r?$", re.M)
CHUNK = 4000
MAX_BYTES = 50_000_000
STATUSES = ("passed", "failed", "skipped")


def publish(tests):
    """Imprime o resultado no log, em linhas `test-results:v1:<n>/<total>:<base64>`."""
    data = base64.b64encode(zlib.compress(json.dumps(tests, ensure_ascii=False).encode("utf-8"), 9)).decode("ascii")
    parts = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]
    print("\n" + "\n".join(f"test-results:v1:{n}/{len(parts)}:{p}" for n, p in enumerate(parts, 1)), flush=True)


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


def run_unittest(start):
    suite = unittest.defaultTestLoader.discover(start)
    result = unittest.TextTestRunner(verbosity=2, resultclass=RecordingResult).run(suite)
    named = [(python_name(start, i), s) for i, s in result.recorded.items()]
    publish([{"id": n, "status": s} for n, s in named if n])
    return 0 if result.testsRun and result.wasSuccessful() else 1


# -------------------------------------------------------------------- vitest
def from_vitest(report, root):
    root, tests = Path(root).resolve(), []
    for suite in report["testResults"]:
        file = Path(os.path.relpath(Path(suite["name"]).resolve(), root)).as_posix()
        for t in suite["assertionResults"]:
            name = " > ".join([a for a in t["ancestorTitles"] if a] + [t["title"]])
            tests.append({"id": f"{file}::{name}", "status": t["status"] if t["status"] in STATUSES else "skipped"})
    return tests


def merge_vitest(root, sources):
    tests, missing = [], []
    for source in sources:
        if Path(source).is_file():
            tests += from_vitest(json.loads(Path(source).read_text(encoding="utf-8")), root)
        else:  # o passo nao chegou a rodar: os testes dele ficam sem prova
            missing.append(source)
    for source in missing:
        print(f"AVISO: sem resultado de {Path(source).name}", file=sys.stderr)
    publish(tests)
    return 0


# ------------------------------------------------------------------- leitura
def read_log(text):
    """Testes publicados no log de um job. ValueError se nao houver exatamente um resultado inteiro e valido."""
    lines = LINE_RE.findall(text)
    if not lines or [(int(n), int(total)) for n, total, _ in lines] != [(n, len(lines)) for n in range(1, len(lines) + 1)]:
        raise ValueError("resultado ausente, incompleto ou repetido")
    try:
        unzip = zlib.decompressobj()
        raw = unzip.decompress(base64.b64decode("".join(p for *_, p in lines), validate=True), MAX_BYTES)
        if not unzip.eof:
            raise ValueError("resultado cortado ou grande demais")
        tests = json.loads(raw.decode("utf-8"))
        if not isinstance(tests, list) or not all(isinstance(t["id"], str) and t["status"] in STATUSES for t in tests):
            raise ValueError("campo invalido")
        return tests
    except (binascii.Error, zlib.error, KeyError, TypeError) as e:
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
    v = sub.add_parser("vitest")
    v.add_argument("--root", default=".")
    v.add_argument("sources", nargs="+")
    a = p.parse_args(argv)
    return run_unittest(a.start) if a.cmd == "unittest" else merge_vitest(a.root, a.sources)


if __name__ == "__main__":
    sys.exit(main())
