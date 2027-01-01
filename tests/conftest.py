from __future__ import annotations
import os, sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


@pytest.fixture
def theme_dir(tmp_path):
    d = tmp_path / "Demo"
    (d / "cursors").mkdir(parents=True)
    (d / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
    (d / "cursors" / "default").write_bytes(os.urandom(4096))
    (d / "cursors" / "pointer").symlink_to("default")
    return d


@pytest.fixture
def run_cli():
    def _run(*args):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        import subprocess
        return subprocess.run([sys.executable, "-m", "xcur_gen", *args],
                              capture_output=True, text=True, env=env)
    return _run
