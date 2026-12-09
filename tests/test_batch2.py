"""Batch 2 regression tests: B2, B10, B15, B7, B12 (review v3-final)."""

import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from annoeva import _utils
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.config import conf as conf_mod
from annoeva.scripts.eva import main
from test_project import DummyDB, make_project


# ---------------------------------------------------------------------------
# B2: required proid + friendly duplicate message
# ---------------------------------------------------------------------------


def test_addproject_cli_requires_p():
    result = CliRunner().invoke(main, ["addproject", "-d", "/tmp"])
    assert result.exit_code != 0
    assert "projectid" in result.output or "-p" in result.output


def test_addproject_duplicate_is_friendly(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    workdir = tmp_path / "proj"
    workdir.mkdir()
    update_db.addproject("P1", "scrna", str(workdir))
    other = tmp_path / "proj2"
    other.mkdir()
    # different workdir so the proid UNIQUE constraint fires (not B1's
    # duplicate-workdir check)
    update_db.addproject("P1", "scrna", str(other))  # must not raise
    out = capsys.readouterr().out
    assert "已存在" in out and "rerun -p P1" in out


# ---------------------------------------------------------------------------
# B10: stat edge cases + finally must not mask constructor errors
# ---------------------------------------------------------------------------


def test_stat_unknown_project_is_friendly(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    update_db.stat("NOPE", all=False)
    assert "Project NOPE not found" in capsys.readouterr().out


def test_stat_detail_null_worksh_shows_default(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.close_db()
    update_db.stat("P1", all=False)
    out = capsys.readouterr().out
    assert f"{tmp_path}/Analysis/work.sh.e" in out
    assert "None.e" not in out


def test_finally_does_not_mask_constructor_error(monkeypatch, tmp_path):
    import sqlite3

    def broken_db(dbpath):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(update_db, "SQLiteDB", broken_db)
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        update_db.addproject("P1", "scrna", str(tmp_path))
    # previously: NameError (tbj unbound in finally) masked the real cause


# ---------------------------------------------------------------------------
# B15: wrapper output goes to wrapper.log, not DEVNULL
# ---------------------------------------------------------------------------


def test_wrapper_exception_lands_in_wrapper_log(monkeypatch, tmp_path):
    """End-to-end with the REAL '-m' entry (also smokes B12): make the
    wrapper crash by turning work.sh.o into a directory; the traceback
    must be captured in wrapper.log instead of vanishing into DEVNULL."""
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    (analysis / "work.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (analysis / "work.sh.o").mkdir()  # open(..., 'w') on a dir -> IsADirectoryError

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv",
                        lambda: [sys.executable, "-m", "annoeva.scripts.eva"])
    # source checkout (not installed): make annoeva importable from the
    # wrapper's cwd (production installs don't need this)
    import annoeva
    from pathlib import Path
    monkeypatch.setenv("PYTHONPATH", str(Path(annoeva.__file__).resolve().parent.parent))
    db = DummyDB()
    make_project(tmp_path).at_sh_v2(db)
    pid = dict((name, value) for _, name, value in db.updates)["pid"]

    import psutil
    try:
        psutil.Process(pid).wait(timeout=30)
    except psutil.NoSuchProcess:
        pass
    log = (analysis / "wrapper.log").read_text(encoding="utf-8")
    assert "Traceback" in log and "IsADirectoryError" in log


def test_wrapper_log_rotates_when_oversized(monkeypatch, tmp_path):
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    (analysis / "work.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    big = analysis / "wrapper.log"
    big.write_text("x" * (2_000_000), encoding="utf-8")

    class FakePopen:
        pid = 4321

        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", FakePopen)
    make_project(tmp_path).at_sh_v2(DummyDB())
    assert (analysis / "wrapper.log.1").exists()
    assert big.stat().st_size < 1_000_000


# ---------------------------------------------------------------------------
# B7: spaced paths survive the whole chain
# ---------------------------------------------------------------------------


def test_run_handles_spaced_worksh(monkeypatch, tmp_path):
    spaced = tmp_path / "my project dir"
    spaced.mkdir()
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = spaced / "work.sh"
    worksh.write_text("echo analysis ok\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(spaced))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", os.getpid())
    db.close_db()

    update_db.run("P1", str(worksh))

    assert (spaced / "work.sh.sign").exists()
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == "done"
    finally:
        db.close_db()


def test_autoconf_chain_quotes_spaced_paths(monkeypatch, tmp_path):
    import shlex
    spaced = tmp_path / "my project"
    analysis = spaced / "Analysis"
    analysis.mkdir(parents=True)
    captured = []

    def fake_generate_shell(shell, content):
        captured.append(content)
        (analysis / "autoconf.sh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf",
                        lambda ptype: f"sh {tmp_path}/prog.sh")
    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)

    project = make_project(spaced)
    project.autoconf = "running"
    db = DummyDB()
    db.state["autoconf"] = "running"
    project.autoconf_run(db)

    content = captured[0]
    assert shlex.quote(str(analysis)) in content
    assert shlex.quote(str(analysis / "work.sh")) in content
    # composite program command preserved as two tokens
    assert content.startswith(f"sh {tmp_path}/prog.sh -in ")


# ---------------------------------------------------------------------------
# B12: argv/cron_cmd helpers + crontab marker migration
# ---------------------------------------------------------------------------


def test_get_annoeva_argv_prefers_current_interpreter():
    assert _utils.get_annoeva_argv() == [sys.executable, "-m", "annoeva.scripts.eva"]


def test_get_annoeva_cron_cmd_prefers_which(monkeypatch):
    monkeypatch.setattr(_utils.shutil, "which", lambda name: "/opt/bin/annoeva")
    assert _utils.get_annoeva_cron_cmd() == "/opt/bin/annoeva"


def test_get_annoeva_cron_cmd_fallback_quotes_spaces(monkeypatch):
    monkeypatch.setattr(_utils.shutil, "which", lambda name: None)
    monkeypatch.setattr(_utils.sys, "executable", "/opt/my python/bin/python")
    cmd = _utils.get_annoeva_cron_cmd()
    assert cmd.startswith("'/opt/my python/bin/python'")
    assert "-m annoeva.scripts.eva" in cmd


class _CrontabFixture:
    """Capture crontab reads/writes for cronlist.add_cron tests."""

    def __init__(self, monkeypatch, initial):
        self.written = None
        self.returncode = 0
        fixture = self

        class FakePopen:
            returncode = 0

            def __init__(self, *a, **k):
                pass

            def communicate(self):
                return (initial.encode("utf-8"), b"")

        def fake_run(argv, input=None, capture_output=None, **kw):
            fixture.written = input.decode("utf-8")
            return SimpleNamespace(returncode=fixture.returncode, stderr=b"mock denied")

        monkeypatch.setattr(conf_mod.subprocess, "Popen", FakePopen)
        monkeypatch.setattr(conf_mod.subprocess, "run", fake_run)


def _cronlist(tmp_path):
    return conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                             program="/usr/local/bin/annoeva")


def test_add_cron_migrates_legacy_lines_in_place(monkeypatch, tmp_path):
    legacy = (
        "MAILTO=ops@example.com\n"
        "*/18 * * * * /old/path/annoeva cron -m 1\n"
        "0 0 1 * * /old/path/annoeva cron -m 2\n"
    )
    fx = _CrontabFixture(monkeypatch, legacy)
    _cronlist(tmp_path).add_cron()
    assert fx.written is not None
    assert "/old/path/annoeva" not in fx.written
    assert fx.written.count("# annoeva:cron:1") == 1
    assert fx.written.count("# annoeva:cron:2") == 1
    assert "MAILTO=ops@example.com" in fx.written  # unrelated lines preserved
    assert "7 3 1 * *" in fx.written  # C2: cleanup never collides with */18


def test_add_cron_idempotent_with_markers(monkeypatch, tmp_path):
    current = (
        "*/18 * * * * /usr/local/bin/annoeva cron -m 1   # annoeva:cron:1\n"
        "7 3 1 * * /usr/local/bin/annoeva cron -m 2   # annoeva:cron:2\n"
    )
    fx = _CrontabFixture(monkeypatch, current)
    _cronlist(tmp_path).add_cron()
    assert fx.written is None  # nothing changed -> crontab untouched


def test_add_cron_appends_when_absent(monkeypatch, tmp_path):
    fx = _CrontabFixture(monkeypatch, "MAILTO=ops@example.com\n")
    _cronlist(tmp_path).add_cron()
    assert fx.written.count("# annoeva:cron:") == 2


def test_add_cron_refuses_without_program(monkeypatch, tmp_path, capsys):
    fx = _CrontabFixture(monkeypatch, "")
    _cronlist(tmp_path).__class__  # construct ok
    cl = _cronlist(tmp_path)
    cl.program = None
    cl.add_cron()
    assert fx.written is None
    assert "拒绝修改 crontab" in capsys.readouterr().err
