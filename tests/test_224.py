# -*- coding: utf-8 -*-
"""v2.2.3 review fix batch — one falsifiable assertion per fix.

M1: stat's two-week filter must not construct pd.Timedelta (numpy>=2.5
    deprecates the generic unit pandas uses internally; future error).
L1: personal_config must not mask a constructor failure with NameError.
L2: rerun/delete aborts are exit 1 — same contract as run's err verdict.
"""
import os

import pytest
from click.testing import CliRunner

from annoeva.config import conf
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.scripts import eva


def _seed(dbpath, *, pstat="-", autoconf="Y", worksh=None, etime=""):
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.insert_tb_sql("P1", "scrna", os.path.dirname(dbpath))
        db.update_tb_value_sql("P1", "pstat", pstat)
        db.update_tb_value_sql("P1", "autoconf", autoconf)
        db.update_tb_value_sql("P1", "etime", etime)
        if worksh:
            db.update_tb_value_sql("P1", "worksh", worksh)
    finally:
        db.close_db()


def _read(dbpath, column):
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute(f"SELECT {column} FROM projects WHERE proid='P1'")
        return db.cur.fetchone()[0]
    finally:
        db.close_db()


# ---------------------------------------------------------------- M1
def test_stat_two_week_filter_avoids_timedelta(monkeypatch, tmp_path, capsys):
    """Environment-independent guard: the stat summary path must not
    construct pd.Timedelta at all (DateOffset is the sanctioned tool)."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="done", etime="2020-01-01 00:00:00")

    def forbidden(*a, **k):
        raise AssertionError("stat must use pd.DateOffset, not pd.Timedelta")

    monkeypatch.setattr(update_db.pd, "Timedelta", forbidden)
    update_db.stat(None, all=False)  # default view runs the two-week filter
    out = capsys.readouterr().out
    assert "P1" not in out  # ancient etime still filtered out


def test_stat_recent_project_survives_filter(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    from datetime import datetime
    _seed(dbpath, pstat="done", etime=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    update_db.stat(None, all=False)
    assert "P1" in capsys.readouterr().out


# ---------------------------------------------------------------- L1
def test_personal_config_constructor_failure_not_masked(monkeypatch, tmp_path):
    monkeypatch.setattr(conf, "DB_DIR", str(tmp_path))
    monkeypatch.setattr(conf, "DB_PATH", str(tmp_path / "projects.db"))

    def boom(**kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(conf, "SQLiteDB", boom)
    # Old code: finally referenced an unbound tbj -> NameError hid the cause.
    with pytest.raises(RuntimeError, match="disk on fire"):
        conf.personal_config()


# ---------------------------------------------------------------- L2 rerun
def test_rerun_returns_true_on_success(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath)
    assert update_db.rerun("P1", all=False) is True
    assert _read(dbpath, "pstat") == "-"


def test_rerun_returns_false_when_not_found(monkeypatch, tmp_path):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    assert update_db.rerun("NOPE", all=False) is False


def test_rerun_returns_false_on_kill_failed(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="run", worksh=str(tmp_path / "work.sh"))
    monkeypatch.setattr(update_db, "kill_worksh_tree", lambda *a, **k: update_db.FAILED)
    assert update_db.rerun("P1", all=False) is False
    assert _read(dbpath, "pstat") == "run"  # abort must not reset state


def test_rerun_returns_false_on_autoconf_kill_failed(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, autoconf="running")
    monkeypatch.setattr(update_db, "kill_autoconf_worker", lambda *a, **k: update_db.FAILED)
    assert update_db.rerun("P1", all=False) is False
    assert _read(dbpath, "autoconf") == "running"


@pytest.mark.parametrize("result,code", [(True, 0), (False, 1)])
def test_rerun_cli_exit_code(monkeypatch, result, code):
    monkeypatch.setattr(eva, "rerun", lambda p, a: result)
    r = CliRunner().invoke(eva.main, ["rerun", "-p", "P1"])
    assert r.exit_code == code


# ---------------------------------------------------------------- L2 delete
def test_delete_returns_true_on_success(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath)
    assert update_db.dele("P1") is True
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT COUNT(*) FROM projects")
        assert db.cur.fetchone()[0] == 0
    finally:
        db.close_db()


def test_delete_returns_false_when_not_found(monkeypatch, tmp_path):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    assert update_db.dele("NOPE") is False


def test_delete_keeps_row_on_kill_failed(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="run", worksh=str(tmp_path / "work.sh"))
    import annoeva.db.database as database
    monkeypatch.setattr(database, "kill_worksh_tree", lambda *a, **k: database.FAILED)
    assert update_db.dele("P1") is False
    assert _read(dbpath, "pstat") == "run"  # row kept: never untrack a live run


@pytest.mark.parametrize("result,code", [(True, 0), (False, 1)])
def test_delete_cli_exit_code(monkeypatch, result, code):
    monkeypatch.setattr(eva, "dele", lambda p: result)
    r = CliRunner().invoke(eva.main, ["delete", "-p", "P1"])
    assert r.exit_code == code


# ---------------------------------------------------------------- M3
def test_delete_help_promises_single_id():
    """The help text must not advertise a multi-ID capability dele() lacks."""
    r = CliRunner().invoke(eva.main, ["delete", "--help"])
    assert "Space-separated" not in r.output
