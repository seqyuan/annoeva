"""Batch 4 regression tests: autoconf worker-ization (design doc)."""

import os
import subprocess
import sys
import time

import psutil
import pytest

from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva._utils import cmdline_matches_autoconf
from test_project import DummyDB, make_project


def _seed(tmp_path, autoconf="N", pstat="-", conf_pid=0):
    dbpath = str(tmp_path / "projects.db")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "autoconf", autoconf)
    db.update_tb_value_sql("P1", "pstat", pstat)
    db.update_tb_value_sql("P1", "conf_pid", conf_pid)
    db.close_db()
    return dbpath


def _read(dbpath, col):
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute(f"SELECT {col} FROM projects WHERE proid='P1'")
        return db.cur.fetchone()[0]
    finally:
        db.close_db()


# ---------------------------------------------------------------------------
# schema migration: legacy DB gains conf_pid idempotently
# ---------------------------------------------------------------------------


def test_legacy_db_migrates_conf_pid(tmp_path):
    dbpath = str(tmp_path / "legacy.db")
    import sqlite3
    conn = sqlite3.connect(dbpath)
    conn.execute("CREATE TABLE projects (id integer primary key, proid text unique not null, autoconf text)")
    conn.execute("INSERT INTO projects (proid, autoconf) VALUES ('OLD', 'N')")
    conn.commit()
    conn.close()
    db = SQLiteDB(dbpath=dbpath)  # __post_init__ -> crt_tb_sql -> migration
    try:
        db.cur.execute("PRAGMA table_info(projects)")
        assert "conf_pid" in {r[1] for r in db.cur.fetchall()}
        db.cur.execute("SELECT proid FROM projects WHERE proid='OLD'")
        assert db.cur.fetchone()[0] == "OLD"  # data preserved
    finally:
        db.close_db()
    SQLiteDB(dbpath=dbpath).close_db()  # second connect: idempotent


# ---------------------------------------------------------------------------
# launcher: claim -> Popen -> conf_pid; gates; claim release on failure
# ---------------------------------------------------------------------------


def test_launch_claims_spawns_and_records_conf_pid(monkeypatch, tmp_path):
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    captured = {}

    class FakePopen:
        pid = 7777

        def __init__(self, args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", FakePopen)
    db = DummyDB()
    project = make_project(tmp_path)
    project.autoconf = "N"
    project.autoconf_launch(db)

    assert captured["args"] == ["/usr/local/bin/annoeva", "autoconf", "-p", "P001"]
    assert captured["kwargs"].get("start_new_session") is True
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "running"
    assert updates["conf_pid"] == 7777


def test_launch_retry_flag_when_prior_err(monkeypatch, tmp_path):
    (tmp_path / "Analysis").mkdir()
    captured = {}

    class FakePopen:
        pid = 7777

        def __init__(self, args, **kwargs):
            captured["args"] = args

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", FakePopen)
    db = DummyDB()
    db.state["autoconf"] = "err"
    project = make_project(tmp_path)
    project.autoconf = "err"
    project.autoconf_launch(db)
    assert "--retry" in captured["args"]


def test_launch_gates(monkeypatch, tmp_path):
    (tmp_path / "Analysis").mkdir()

    def fail_popen(*a, **k):
        raise AssertionError("must not launch")

    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", fail_popen)
    for autoconf, pstat in (("Y", "-"), ("running", "-"), ("N", "run")):
        db = DummyDB()
        db.state["autoconf"] = autoconf
        project = make_project(tmp_path)
        project.autoconf = autoconf
        project.pstat = pstat
        project.autoconf_launch(db)
        assert db.updates == []


def test_launch_releases_claim_on_popen_failure(monkeypatch, tmp_path):
    (tmp_path / "Analysis").mkdir()

    def broken_popen(*a, **k):
        raise OSError("spawn failed")

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", broken_popen)
    db = DummyDB()
    project = make_project(tmp_path)
    project.autoconf = "N"
    with pytest.raises(OSError):
        project.autoconf_launch(db)
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "N"  # claim released


# ---------------------------------------------------------------------------
# worker: duplicate refusal, pstat gate, success/err finalization
# ---------------------------------------------------------------------------


def _fake_program(monkeypatch, tmp_path, succeed=True):
    analysis = tmp_path / "Analysis"
    analysis.mkdir(exist_ok=True)
    autoconf_sh = analysis / "autoconf.sh"

    def fake_generate_shell(shell, content):
        body = "#!/bin/sh\n"
        if succeed:
            body += f"echo Live_long_and_prosper > {autoconf_sh}.sign\n"
        else:
            body += "exit 1\n"
        autoconf_sh.write_text(body, encoding="utf-8")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)


def test_worker_success_finalizes_with_ownership(monkeypatch, tmp_path):
    dbpath = _seed(tmp_path)
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _fake_program(monkeypatch, tmp_path, succeed=True)

    update_db.autoconf_worker("P1")

    assert _read(dbpath, "autoconf") == "Y"
    assert _read(dbpath, "conf_pid") == os.getpid()


def test_worker_refused_while_lock_held(monkeypatch, tmp_path, capsys):
    dbpath = _seed(tmp_path)
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    lockpath = os.path.join(update_db.LOCKS_DIR, "P1.autoconf.lock")
    with update_db.cron_lock(lockpath) as acquired:
        assert acquired
        update_db.autoconf_worker("P1")
    assert "正在执行" in capsys.readouterr().out
    assert _read(dbpath, "autoconf") == "N"  # untouched


def test_worker_refuses_while_analysis_running(monkeypatch, tmp_path, capsys):
    dbpath = _seed(tmp_path, pstat="run")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    update_db.autoconf_worker("P1")
    assert "分析进行中" in capsys.readouterr().out
    assert _read(dbpath, "autoconf") == "N"


def test_worker_err_notifies_once_retry_silent(monkeypatch, tmp_path):
    dbpath = _seed(tmp_path)
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _fake_program(monkeypatch, tmp_path, succeed=False)
    calls = []
    monkeypatch.setattr("annoeva.db.project.notify_error", lambda *a: calls.append(a) or True)

    update_db.autoconf_worker("P1")           # N -> running -> err: notify
    assert len(calls) == 1
    assert _read(dbpath, "autoconf") == "err"
    update_db.autoconf_worker("P1")           # err -> running -> err: silent retry
    assert len(calls) == 1


def test_finalize_ownership_guard_on_real_sqlite(tmp_path):
    dbpath = _seed(tmp_path, autoconf="running", conf_pid=111)
    db = SQLiteDB(dbpath=dbpath)
    try:
        assert db.finalize_autoconf_sql("P1", "err", 222) is False  # not the owner
        assert db.finalize_autoconf_sql("P1", "Y", 111) is True
        assert db.finalize_autoconf_sql("P1", "err", 111) is False  # no longer 'running'
    finally:
        db.close_db()


# ---------------------------------------------------------------------------
# check_autoconf_stat: live worker waits; sign -> Y; dead + no sign -> err
# ---------------------------------------------------------------------------


def test_cmdline_matches_autoconf_tokens():
    assert cmdline_matches_autoconf(
        ["/usr/bin/python", "-m", "annoeva.scripts.eva", "autoconf", "-p", "P1"], "P1") is True
    assert cmdline_matches_autoconf(
        ["vim", "autoconf", "-p", "P2"], "P1") is False
    assert cmdline_matches_autoconf(["tail", "-f", "autoconf.sh.e"], "P1") is False


def test_check_autoconf_stat_waits_for_live_worker(monkeypatch, tmp_path):
    dbpath = _seed(tmp_path, autoconf="running")
    # D5: entry is anchored at argv[0] — use an executable NAMED annoeva
    # (a sleep script) so the shape matches without running real code
    fake_bin = tmp_path / "annoeva"
    fake_bin.write_text("#!/bin/sh\nsleep 15\n:\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    proc = subprocess.Popen(
        [str(fake_bin), "autoconf", "-p", "P1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        db = SQLiteDB(dbpath=dbpath)
        try:
            db.update_tb_value_sql("P1", "conf_pid", proc.pid)
            from annoeva.db.project import Project
            from pandas import read_sql
            pro = Project.from_series(read_sql(
                "SELECT * FROM projects WHERE proid='P1'", con=db.conn).iloc[0])
            pro.check_autoconf_stat(db)
        finally:
            db.close_db()
        assert _read(dbpath, "autoconf") == "running"  # untouched
    finally:
        proc.kill()
        proc.wait()


def test_check_autoconf_stat_sign_means_y(tmp_path):
    dbpath = _seed(tmp_path, autoconf="running", conf_pid=999999999)
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    (analysis / "autoconf.sh.sign").write_text("Live_long_and_prosper\n", encoding="utf-8")
    db = SQLiteDB(dbpath=dbpath)
    try:
        from annoeva.db.project import Project
        from pandas import read_sql
        pro = Project.from_series(read_sql(
            "SELECT * FROM projects WHERE proid='P1'", con=db.conn).iloc[0])
        pro.check_autoconf_stat(db)
    finally:
        db.close_db()
    assert _read(dbpath, "autoconf") == "Y"


def test_check_autoconf_stat_dead_worker_no_sign_err(monkeypatch, tmp_path):
    dbpath = _seed(tmp_path, autoconf="running", conf_pid=999999999)
    (tmp_path / "Analysis").mkdir()
    monkeypatch.setattr("annoeva.db.project.WORK_STAT_FINALIZE_GRACE_SECONDS", 0)
    calls = []
    monkeypatch.setattr("annoeva.db.project.notify_error", lambda *a: calls.append(a) or True)
    db = SQLiteDB(dbpath=dbpath)
    try:
        from annoeva.db.project import Project
        from pandas import read_sql
        pro = Project.from_series(read_sql(
            "SELECT * FROM projects WHERE proid='P1'", con=db.conn).iloc[0])
        pro.check_autoconf_stat(db)
    finally:
        db.close_db()
    assert _read(dbpath, "autoconf") == "err"
    assert len(calls) == 1
