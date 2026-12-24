"""Copia do CLI num repositorio git temporario com a branch factory/FF-001, para os testes que rodam o CLI em
subprocesso e precisam dela (o factory.py usa como repositorio a pasta pai dele, nao o clone dos testes)."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _cleanup(tmp):
    # no Windows os objetos do git sao somente leitura
    for path in Path(tmp.name).rglob("*"):
        if path.is_file():
            path.chmod(0o666)
    tmp.cleanup()


def cli_repo(testcase):
    """Devolve o caminho do factory.py copiado. O estado continua no FACTORY_HOME de quem chama."""
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(_cleanup, tmp)
    repo = Path(tmp.name) / "repo"
    (repo / "factory").mkdir(parents=True)
    for source in [*(ROOT / "factory").glob("*.py"), ROOT / "factory" / "config.json"]:
        shutil.copy(source, repo / "factory" / source.name)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    for args in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "base"), ("branch", "factory/FF-001")):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, env=env,
                       check=True, capture_output=True, timeout=60)
    return repo / "factory" / "factory.py"
