"""Batch 1 regression tests: B13, B1, B6, B3, B14 (review v3-final)."""

import json
import os
import subprocess
import sys
import time

import psutil
import pytest

from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva._utils import (kill_worksh_tree, cmdline_matches_worksh,
                              KILLED, NOT_RUNNING, FAILED)
from test_project import DummyDB, make_project


# ---------------------------------------------------------------------------
# B13: fresh install works without `annoeva conf`
# ---------------------------------------------------------------------------


def test_sqlitedb_creates_table_on_connect(tmp_path):
    db = SQLiteDB(dbpath=str(tmp_path / "fresh.db"))
    try:
        db.cur.execute("SELECT count(*) FROM projects")
        assert db.cur.fetchone()[0] == 0
    finally:
        db.close_db()


def test_addproject_works_on_fresh_home(monkeypatch, tmp_path):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "fresh.db"))
    workdir = tmp_path / "proj"
    workdir.mkdir()
    update_db.addproject("P1", "scrna", str(workdir))  # must not raise
    db = SQLiteDB(dbpath=str(tmp_path / "fresh.db"))
    try:
        db.cur.execute("SELECT proid FROM projects")
        assert db.cur.fetchone()[0] == "P1"
    finally:
        db.close_db()


# ---------------------------------------------------------------------------
# B1: workdir normalization / validation / no cwd pollution
# ---------------------------------------------------------------------------


def test_insert_normalizes_relative_workdir(tmp_path, monkeypatch):
    workdir = tmp_path / "relproj"
    workdir.mkdir()
    monkeypatch.chdir(tmp_path)
    db = SQLiteDB(dbpath=str(tmp_path / "projects.db"))
    try:
        db.insert_tb_sql("P1", "scrna", "relproj")
        db.cur.execute("SELECT workdir FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == str(workdir)
    finally:
        db.close_db()


def test_insert_rejects_missing_and_duplicate_workdir(tmp_path):
    db = SQLiteDB(dbpath=str(tmp_path / "projects.db"))
    try:
        with pytest.raises(ValueError, match="目录不存在"):
            db.insert_tb_sql("P1", "scrna", str(tmp_path / "nope"))
        workdir = tmp_path / "proj"
        workdir.mkdir()
        db.insert_tb_sql("P1", "scrna", str(workdir))
        with pytest.raises(ValueError, match="已由项目 P1 监控"):
            db.insert_tb_sql("P2", "scrna", str(workdir))
        # N3: symlink alias to the same dir must also be rejected
        alias = tmp_path / "alias"
        alias.symlink_to(workdir)
        with pytest.raises(ValueError, match="已由项目 P1 监控"):
            db.insert_tb_sql("P3", "scrna", str(alias))
    finally:
        db.close_db()


def test_addproject_prints_friendly_error_for_bad_workdir(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    update_db.addproject("P1", "scrna", str(tmp_path / "nope"))  # must not raise
    assert "目录不存在" in capsys.readouterr().out


def test_at_sh_v2_does_not_pollute_cwd(monkeypatch, tmp_path):
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    (analysis / "work.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    captured = {}

    class FakePopen:
        pid = 4321

        def __init__(self, *args, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", FakePopen)
    before = os.getcwd()
    make_project(tmp_path).at_sh_v2(DummyDB())
    assert os.getcwd() == before
    assert captured.get("cwd") == str(analysis)


def test_doctor_lists_relative_workdirs(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    db = SQLiteDB(dbpath=dbpath)
    # bypass insert normalization to simulate legacy dirty data
    db.cur.execute(
        "INSERT INTO projects (user, proid, ptype, workdir, pstat, run_num) "
        "VALUES ('u', 'LEGACY', 'scrna', './relproj', '-', 0)"
    )
    db.conn.commit()
    db.close_db()
    update_db.doctor()
    out = capsys.readouterr().out
    assert "相对路径" in out and "LEGACY" in out and "不自动迁移" in out


# ---------------------------------------------------------------------------
# B6: token matching — impostors must not match, real runners must
# ---------------------------------------------------------------------------


def test_impostor_argv_with_log_path_is_not_matched(tmp_path):
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n", encoding="utf-8")
    # impostor: argv contains work.sh.e (the old substring check matched it)
    imp = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(15)", str(worksh) + ".e"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(0.3)
        from annoeva.db.project import Project
        p = object.__new__(Project)
        assert p._process_matches_worksh(imp.pid, str(worksh)) is False
        assert p._find_running_worksh_pid(str(worksh)) != imp.pid
        assert kill_worksh_tree(imp.pid, str(worksh)) == NOT_RUNNING
        assert psutil.pid_exists(imp.pid) and psutil.Process(imp.pid).is_running()
    finally:
        imp.kill()
        imp.wait()


def test_real_runner_is_matched_and_killed(tmp_path):
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n", encoding="utf-8")
    proc = subprocess.Popen(["/bin/sh", str(worksh)])
    try:
        time.sleep(0.3)
        from annoeva.db.project import Project
        p = object.__new__(Project)
        assert p._process_matches_worksh(proc.pid, str(worksh)) is True
        assert kill_worksh_tree(proc.pid, str(worksh)) == KILLED
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def test_relative_invocation_matched_via_realpath(tmp_path):
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    worksh = analysis / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n", encoding="utf-8")
    proc = subprocess.Popen(["sh", "work.sh"], cwd=str(analysis))
    try:
        time.sleep(0.3)
        assert cmdline_matches_worksh(["sh", "work.sh"], str(worksh),
                                      psutil.Process(proc.pid)) is True
        # without proc (no cwd resolution) relative args are conservatively skipped
        assert cmdline_matches_worksh(["sh", "work.sh"], str(worksh)) is False
    finally:
        proc.kill()
        proc.wait()


def test_access_denied_is_conservative_false(monkeypatch, tmp_path):
    from annoeva.db.project import Project
    p = object.__new__(Project)

    def denied(pid):
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr("annoeva.db.project.psutil.Process", denied)
    assert p._process_matches_worksh(12345, str(tmp_path / "work.sh")) is False


# ---------------------------------------------------------------------------
# B3: autoconf timeout + heartbeat + stall alert
# ---------------------------------------------------------------------------


def test_autoconf_timeout_kills_and_marks_err(monkeypatch, tmp_path):
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    autoconf_sh = analysis / "autoconf.sh"

    def fake_generate_shell(shell, content):
        autoconf_sh.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)
    monkeypatch.setattr("annoeva.db.project.get_autoconf_timeout", lambda default=600: 1)
    calls = []
    monkeypatch.setattr("annoeva.db.project.notify_error",
                        lambda *a: calls.append(a) or True)

    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    start = time.time()
    project.autoconf_run(db)
    assert time.time() - start < 15  # did not wait for sleep 30

    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "err"
    assert len(calls) == 1
    assert "timeout" in (analysis / "autoconf.sh.e").read_text(encoding="utf-8")
    # no zombie left behind: the sh parent was reaped via communicate()
    # (children killed by kill_process_tree; nothing of ours remains)


def test_heartbeat_written_per_phase(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    workdir = tmp_path / "proj"
    workdir.mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(workdir))
    db.close_db()

    update_db.update_projects_status()

    with open(update_db.HEARTBEAT_PATH) as f:
        hb = json.load(f)
    assert hb["phase"] == "pass_end"  # C11: pass boundary beats last
    assert hb["projects"] == 1
    assert time.time() - hb["ts"] < 60


def test_stall_alert_fires_once_and_dedups(monkeypatch, tmp_path):
    # stale heartbeat: 2 hours old, stuck at autoconf of P9
    with open(update_db.HEARTBEAT_PATH, "w") as f:
        json.dump({"ts": time.time() - 7200, "proid": "P9", "phase": "autoconf"}, f)
    sent = []
    monkeypatch.setattr(update_db, "notify_text", lambda text: sent.append(text) or True)

    with update_db.cron_lock():
        update_db.cron(1)  # lock held -> skip + stall check
        assert len(sent) == 1
        assert "P9" in sent[0] and "autoconf" in sent[0] and "停摆" in sent[0]
        update_db.cron(1)  # within dedup window -> silent
        assert len(sent) == 1


def test_fresh_heartbeat_does_not_alert(monkeypatch, tmp_path):
    with open(update_db.HEARTBEAT_PATH, "w") as f:
        json.dump({"ts": time.time(), "proid": "P1", "phase": "stat"}, f)
    sent = []
    monkeypatch.setattr(update_db, "notify_text", lambda text: sent.append(text) or True)
    with update_db.cron_lock():
        update_db.cron(1)
    assert sent == []


# ---------------------------------------------------------------------------
# B14: dirstat diagnostics
# ---------------------------------------------------------------------------


def test_check_dirstat_reports_missing_dirs(tmp_path, capsys, monkeypatch):
    import sys
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    project = make_project(tmp_path)
    project.dirstat = "N"
    db = DummyDB()
    project.check_dirstat(db)
    out = capsys.readouterr().out
    assert "dirstat=N" in out
    for d in ("info", "Filter", "Analysis"):
        assert f"{tmp_path}/{d}" in out
    assert db.updates == []  # still N, nothing written
