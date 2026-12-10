# -*- coding: utf-8 -*-
"""v2.2.5 review fix batch (F-series) — one falsifiable assertion per fix.

F6: a sign that cannot be removed (ESTALE/EROFS/EACCES) must never yield
    a false done: the wrapper refuses to execute and finalizes err.
F2: check_work_stat finalization is ownership-guarded — a deleted row or
    a concurrent rerun reset must not be clobbered nor fire an err alert.
F1: launch failure (Analysis/ unwritable) alerts via notify_text_dedup
    instead of silently sitting at pstat='-' forever.
F4: busy_timeout — a second writer waits instead of instant 'locked'.
F3: manual run that did not finalize says so (README contract).
F7: stat's >30 truncation announces hidden info='N' projects.
F5: per-project scan exceptions surface as red 'errors: N' in stat.
"""
import errno
import os
import shlex
import threading
import time as time_mod

import pandas as pd
import pytest

from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.db.project import Project
import annoeva.db.project as project_mod
import annoeva.notify as notify_mod


def _seed(dbpath, proid="P1", *, pstat="-", autoconf="Y", worksh=None,
          pid=0, info="Y", data="Y", dirstat="Y", etime="", workdir=None):
    if workdir is None:
        workdir = os.path.dirname(dbpath)
    os.makedirs(workdir, exist_ok=True)
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.insert_tb_sql(proid, "scrna", workdir)
        for col, val in (("pstat", pstat), ("autoconf", autoconf),
                         ("info", info), ("data", data), ("dirstat", dirstat),
                         ("etime", etime), ("pid", pid)):
            db.update_tb_value_sql(proid, col, val)
        if worksh:
            db.update_tb_value_sql(proid, "worksh", worksh)
        db.conn.commit()
    finally:
        db.close_db()


def _read(dbpath, column, proid="P1"):
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute(f"SELECT {column} FROM projects WHERE proid=?", (proid,))
        row = db.cur.fetchone()
        return row[0] if row else None
    finally:
        db.close_db()


def _load(dbpath, proid="P1"):
    """The scan's view: read the row into a Project, as the cron pass does."""
    db = SQLiteDB(dbpath=dbpath)
    try:
        row = pd.read_sql("SELECT * FROM projects WHERE proid=?",
                          con=db.conn, params=(proid,)).iloc[0]
        return Project.from_series(row), db
    except Exception:
        db.close_db()
        raise


def _make_worksh(tmp_path, success=True):
    """Pre-decorated script (contains finish_string -> decorate is a no-op,
    no GNU-date dependency, no 10s tail sleep)."""
    worksh = str(tmp_path / "work.sh")
    with open(worksh, "w") as f:
        f.write("#!/bin/bash\n# Live_long_and_prosper\n")
        if success:
            f.write(f"echo Live_long_and_prosper > {shlex.quote(worksh + '.sign')}\n")
        else:
            f.write("exit 1\n")
    return worksh


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(time_mod, "sleep", lambda s: None)


# ---------------------------------------------------------------- F6
def test_f6_sign_estale_refuses_run_and_finalizes_err(monkeypatch, tmp_path, no_sleep):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _make_worksh(tmp_path)
    # The stale sign from the PREVIOUS attempt survives removal (ESTALE).
    with open(worksh + ".sign", "w") as f:
        f.write("Live_long_and_prosper\n")
    _seed(dbpath, pstat="run", pid=os.getpid(), worksh=worksh)

    real_remove = os.remove

    def flaky_remove(path):
        if str(path).endswith(".sign"):
            raise OSError(errno.ESTALE, "Stale file handle", str(path))
        return real_remove(path)

    monkeypatch.setattr(os, "remove", flaky_remove)

    def forbidden(*a, **k):
        raise AssertionError("must NOT execute work.sh with a stale sign alive")

    monkeypatch.setattr(update_db.subprocess, "Popen", forbidden)
    alerts = []
    monkeypatch.setattr(update_db, "notify_error",
                        lambda *a, **k: alerts.append(a) or True)

    assert update_db._execute_run("P1", worksh) == "err"
    assert _read(dbpath, "pstat") == "err"          # never 'done', never left 'run'
    assert len(alerts) == 1                          # exactly one err notification
    with open(worksh + ".e") as f:
        assert "残留" in f.read()                    # .e points at the real cause


def test_f6_filenotfound_still_runs_to_done(monkeypatch, tmp_path, no_sleep):
    """The benign case (no stale sign) must not regress."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _make_worksh(tmp_path)
    _seed(dbpath, pstat="run", pid=os.getpid(), worksh=worksh)
    assert update_db._execute_run("P1", worksh) == "done"
    assert _read(dbpath, "pstat") == "done"


def test_f6_rerun_survives_oserror_on_artifacts(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _make_worksh(tmp_path)
    _seed(dbpath, worksh=worksh)

    def denied(path):
        raise OSError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(os, "remove", denied)
    assert update_db.rerun("P1", all=False) is True
    assert _read(dbpath, "pstat") == "-"


# ---------------------------------------------------------------- F2
def test_f2_deleted_row_no_alert(monkeypatch, tmp_path, no_sleep):
    """The exact A-2 shape: scan reads row -> on-call deletes -> finalize.
    The old code fired an err alert for a project that no longer exists."""
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, pstat="run")
    pro, db = _load(dbpath)
    try:
        db.cur.execute("DELETE FROM projects WHERE proid='P1'")
        db.conn.commit()
        alerts = []
        monkeypatch.setattr(project_mod, "notify_error",
                            lambda *a, **k: alerts.append(a) or True)
        pro.check_work_stat(db)  # no sign, no live pid -> would finalize err
        db.cur.execute("SELECT COUNT(*) FROM projects")
        assert db.cur.fetchone()[0] == 0
        assert alerts == []                          # the lie must not happen
    finally:
        db.close_db()


def test_f2_rerun_race_keeps_dash_and_silent(monkeypatch, tmp_path, no_sleep):
    """Deeper race: the grace recheck saw 'run', rerun reset lands after it.
    The conditional UPDATE (not the recheck) is the last line of defense."""
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, pstat="run")
    pro, db = _load(dbpath)
    try:
        db.update_tb_value_sql("P1", "pstat", "-")   # concurrent rerun
        db.conn.commit()
        monkeypatch.setattr(pro, "_get_current_pstat", lambda s: "run")  # stale recheck
        alerts = []
        monkeypatch.setattr(project_mod, "notify_error",
                            lambda *a, **k: alerts.append(a) or True)
        pro.check_work_stat(db)
        assert _read(dbpath, "pstat") == "-"         # not clobbered to err
        assert alerts == []
    finally:
        db.close_db()


def test_f2_normal_err_still_alerts_once(monkeypatch, tmp_path, no_sleep):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, pstat="run")
    pro, db = _load(dbpath)
    try:
        alerts = []
        monkeypatch.setattr(project_mod, "notify_error",
                            lambda *a, **k: alerts.append(a) or True)
        pro.check_work_stat(db)
        assert _read(dbpath, "pstat") == "err"
        assert len(alerts) == 1
    finally:
        db.close_db()


def test_f2_sign_done_deleted_row_no_resurrection(monkeypatch, tmp_path, no_sleep):
    """Early sign->done branch is guarded too: no write against a dead row."""
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, pstat="run")
    worksh = str(tmp_path / "work.sh")
    os.makedirs(tmp_path / "Analysis", exist_ok=True)
    with open(str(tmp_path / "Analysis" / "work.sh.sign"), "w") as f:
        f.write("Live_long_and_prosper\n")
    pro, db = _load(dbpath)
    try:
        pro.worksh = worksh
        db.cur.execute("DELETE FROM projects WHERE proid='P1'")
        db.conn.commit()
        pro.check_work_stat(db)                      # must not raise
        db.cur.execute("SELECT COUNT(*) FROM projects")
        assert db.cur.fetchone()[0] == 0
    finally:
        db.close_db()


# ---------------------------------------------------------------- F1 / G7
def test_f1_launch_failure_is_err_no_retry(monkeypatch, tmp_path):
    """G7 (maintainer ruling): work-side launch failure -> err, no self-heal.
    err leaves the scan set, so a second pass is a no-op and alerts once."""
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath)                                    # workdir=tmp_path, no Analysis/
    sent = []
    monkeypatch.setattr(notify_mod, "notify_text",
                        lambda text, *a, **k: sent.append(text) or True)

    pro, db = _load(dbpath)
    try:
        with pytest.raises(FileNotFoundError):
            pro.at_sh_v2(db)
    finally:
        db.close_db()
    assert _read(dbpath, "pstat") == "err"           # G7: not '-', no auto-retry
    assert _read(dbpath, "etime")                    # end time recorded
    assert len(sent) == 1 and "启动失败" in sent[0] and "P1" in sent[0]

    # err is outside the scan set (run/'-'): the next pass does nothing.
    pro2, db2 = _load(dbpath)
    try:
        pro2.at_sh_v2(db2)                           # early return, no raise
    finally:
        db2.close_db()
    assert _read(dbpath, "pstat") == "err"
    assert len(sent) == 1                            # no second alert


def test_f1_autoconf_launch_failure_alerts_and_releases(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, autoconf="N")
    sent = []
    monkeypatch.setattr(notify_mod, "notify_text",
                        lambda text, *a, **k: sent.append(text) or True)
    pro, db = _load(dbpath)
    try:
        with pytest.raises(FileNotFoundError):
            pro.autoconf_launch(db)
    finally:
        db.close_db()
    assert _read(dbpath, "autoconf") == "N"          # claim released
    assert len(sent) == 1 and "autoconf" in sent[0]


# ---------------------------------------------------------------- F4
def test_f4_second_writer_waits_instead_of_locked(tmp_path):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath)
    db1 = SQLiteDB(dbpath=dbpath)
    db2 = SQLiteDB(dbpath=dbpath)                    # connect BEFORE the lock
    try:
        db1.conn.execute("BEGIN IMMEDIATE")
        db1.cur.execute("UPDATE projects SET pstat='run' WHERE proid='P1'")
        # Release after 0.3s: without busy_timeout db2 fails instantly.
        threading.Timer(0.3, db1.conn.rollback).start()
        t0 = time_mod.monotonic()
        db2.update_tb_value_sql("P1", "pstat", "done")
        db2.conn.commit()                            # must wait, not raise
        assert time_mod.monotonic() - t0 < 5
        assert _read(dbpath, "pstat") == "done"
    finally:
        db1.close_db()
        db2.close_db()


# ---------------------------------------------------------------- F3
def test_f3_manual_run_says_it_did_not_finalize(monkeypatch, tmp_path, capsys, no_sleep):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _make_worksh(tmp_path)
    _seed(dbpath, pstat="err", worksh=worksh)        # the classic manual rerun
    assert update_db._execute_run("P1", worksh) == "done"
    assert "未写入项目状态" in capsys.readouterr().out
    assert _read(dbpath, "pstat") == "err"           # err needs human confirmation


# ---------------------------------------------------------------- F7
def test_f7_truncation_announces_hidden_projects(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    from datetime import datetime
    recent = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for i in range(31):
        _seed(dbpath, proid=f"FIN{i}", pstat="done", etime=recent,
              workdir=str(tmp_path / f"FIN{i}"))
    _seed(dbpath, proid="NEWP", info="N", dirstat="N",
          workdir=str(tmp_path / "NEWP"))
    update_db.stat(None, all=False)
    out = capsys.readouterr().out
    assert "NEWP" not in out
    assert "已隐藏 1 个" in out and "stat -a" in out
    update_db.stat(None, all=True)
    assert "NEWP" in capsys.readouterr().out


# ---------------------------------------------------------------- F5
def test_f5_systematic_scan_failure_is_red(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, proid="P1", workdir=str(tmp_path / "P1"))
    _seed(dbpath, proid="P2", workdir=str(tmp_path / "P2"))

    def boom(series):
        raise RuntimeError("schema regression")

    monkeypatch.setattr(update_db.Project, "from_series", boom)
    update_db.update_projects_status()
    update_db.stat(None, all=False)
    out = capsys.readouterr().out
    assert "errors: 2" in out and "\033[31m" in out


def test_f5_healthy_scan_has_no_errors_text(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, dirstat="N", info="N", data="N", autoconf="N")
    update_db.update_projects_status()
    update_db.stat(None, all=False)
    assert "errors:" not in capsys.readouterr().out
