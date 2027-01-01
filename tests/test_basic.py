from __future__ import annotations
import tarfile
from pathlib import Path

import pytest

from xcur_gen import (generate, package_theme, parse_output_meta,
                      python_install)
from xcur_gen.archive_formats import pick_format, stream_accepts, tar_mode
from xcur_gen.core import build_stub, payload_offset, self_check, validate_theme


def test_validate_theme(tmp_path):
    with pytest.raises(SystemExit):
        validate_theme(tmp_path)          # 不是目录
    with pytest.raises(SystemExit):
        validate_theme(tmp_path / "x")    # 缺 cursors/


def test_meta_names():
    from xcur_gen import is_meta_name
    assert is_meta_name("@stdout")
    assert not __import__("xcur_gen").is_meta_name("a")
    assert parse_output_meta("@stdout") == ("fd", 1)
    assert parse_output_meta("@stderr") == ("fd", 2)
    assert parse_output_meta("@fd:3") == ("fd", 3)
    assert parse_output_meta("a.txt")[0] == "path"


def test_formats():
    assert tar_mode("tar.gz") == "w:gz"
    assert stream_accepts("tar.gz") and stream_accepts("zip")
    assert pick_format("tgz")[0] == "tgz"


def test_package_theme(theme_dir, tmp_path):
    out = tmp_path / "Demo.tar.gz"
    rc = package_theme(theme_dir, tmp_path, out_opt=out)
    assert rc == 0
    with tarfile.open(out) as tf:
        names = tf.getnames()
    assert names and all(n.split("/")[0] == "Demo" for n in names)
    assert "Demo/cursors/default" in names


def test_generate_and_selfcheck(theme_dir, tmp_path):
    out = tmp_path / "install.sh"
    rc = generate(theme_dir, out, "local", True, "/usr/local/share/icons")
    assert rc == 0
    off = payload_offset(out)
    assert off and out.read_bytes()[off:off + 2] != b"#!"
    with pytest.raises(SystemExit):
        self_check(out, "0" * 64, True)


def test_build_stub_minimal():
    blob = build_stub("Demo", "local", True, "ab" * 32, "/usr/local/share/icons")
    assert b"Demo" in blob


def test_python_install(theme_dir, tmp_path):
    dest = tmp_path / "dest" / "Demo"
    rc = python_install(theme_dir, "local", str(tmp_path / "dest"), False,
                        "/usr/local/share/icons", ["xcur-gen"])
    assert rc == 0
    assert (dest / "cursors" / "default").is_file()
    assert (dest / "cursors" / "pointer").is_symlink()


def test_cli_help(run_cli):
    r = run_cli("--help")
    assert r.returncode == 0 and "xcur-gen" in r.stderr


def test_cli_package_and_install(theme_dir, tmp_path, run_cli):
    r = run_cli(str(theme_dir), "--package", "-o", str(tmp_path / "D.tar.gz"))
    assert r.returncode == 0, r.stderr
    r = run_cli("--install", str(tmp_path / "D.tar.gz"),
                "--install-path", str(tmp_path / "inst"))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "inst" / "Demo" / "cursors" / "default").is_file()
