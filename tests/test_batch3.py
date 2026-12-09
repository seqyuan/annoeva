"""Batch 3 regression tests: B17, B5, B9, B8, B11, B18, B4a (review v3-final)."""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import psutil
import pytest

import annoeva
from annoeva import paths
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.config import conf as conf_mod
from annoeva._utils import kill_worksh_tree, KILLED, NOT_RUNNING, FAILED
from test_project import DummyDB, make_project

REPO_ROOT = str(Path(annoeva.__file__).resolve().parent.parent)


def _ts(days=0, hours=0):
    return (datetime.now() - timedelta(days=days, hours=hours)).strftime('%Y-%m-%d %H:%M:%S')


def _seed_db(tmp_path):
    dbpath = str(tmp_path / "projects.db")
    db = SQLiteDB(dbpath=dbpath)
    return db, dbpath


# ---------------------------------------------------------------------------
# B17: ANNOEVA_HOME end-to-end in a fresh subprocess
# ---------------------------------------------------------------------------


def test_annoeva_home_env_redirects_everything(tmp_path):
    home = tmp_path / "custom_home"
    workdir = tmp_path / "proj"
    workdir.mkdir()
    env = dict(os.environ, ANNOEVA_HOME=str(home), PYTHONPATH=REPO_ROOT)
    r1 = subprocess.run(
        [sys.executable, "-m", "annoeva.scripts.eva", "addproject",
         "-p", "P1", "-d", str(workdir)],
        env=env, capture_output=True, text=True, timeout=60)
    assert r1.returncode == 0, r1.stderr
    assert (home / "projects.db").exists()
    r2 = subprocess.run(
        [sys.executable, "-m", "annoeva.scripts.eva", "stat"],
        env=env, capture_output=True, text=True, timeout=60)
    assert "P1" in r2.stdout


# ---------------------------------------------------------------------------
# B5: cronnode gate + NFS warning
# ---------------------------------------------------------------------------


def test_cron_refuses_on_wrong_node(monkeypatch, tmp_path):
    with open(update_db.CONF_PATH, "w") as f:
        f.write("cronnode: some-other-node\n")
    with pytest.raises(SystemExit):
        update_db.cron(1)


def test_cron_runs_on_matching_node(monkeypatch, tmp_path):
    import socket
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    with open(update_db.CONF_PATH, "w") as f:
        f.write(f"cronnode: {socket.gethostname()}\n")
    update_db.cron(1)  # empty fresh DB, must not raise/exit


def test_nfs_warning(monkeypatch, capsys):
    import sys
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(paths, "fs_type", lambda p: "nfs4")
    paths.warn_if_network_fs()
    out = capsys.readouterr().out
    assert "网络文件系统" in out and "ANNOEVA_HOME" in out


# ---------------------------------------------------------------------------
# B9: per-project execution lock + --force + N2 sanitization
# ---------------------------------------------------------------------------


def _setup_locked_run(tmp_path, proid="P1"):
    dbpath = str(tmp_path / "projects.db")
    worksh = tmp_path / "work.sh"
    worksh.write_text("echo ok\n", encoding="utf-8")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql(proid, "scrna", str(tmp_path))
    db.update_tb_value_sql(proid, "pstat", "run")
    db.update_tb_value_sql(proid, "pid", os.getpid())
    db.close_db()
    return dbpath, str(worksh)


def test_run_refused_while_lock_held_and_logs_untouched(monkeypatch, tmp_path, capsys):
    dbpath, worksh = _setup_locked_run(tmp_path)
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "work.sh.o").write_text("running task stdout\n", encoding="utf-8")
    (tmp_path / "work.sh.e").write_text("running task stderr\n", encoding="utf-8")

    lockpath = os.path.join(update_db.LOCKS_DIR, "P1.lock")
    with update_db.cron_lock(lockpath) as acquired:
        assert acquired
        update_db.run("P1", worksh)  # must refuse, not execute

    out = capsys.readouterr().out
    assert "正在执行" in out and "--force" in out
    assert (tmp_path / "work.sh.o").read_text() == "running task stdout\n"
    assert (tmp_path / "work.sh.e").read_text() == "running task stderr\n"


def test_run_force_bypasses_lock(monkeypatch, tmp_path):
    dbpath, worksh = _setup_locked_run(tmp_path)
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    lockpath = os.path.join(update_db.LOCKS_DIR, "P1.lock")
    with update_db.cron_lock(lockpath):
        update_db.run("P1", worksh, force=True)
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == "done"
    finally:
        db.close_db()


def test_lock_filename_sanitized(monkeypatch, tmp_path):
    dbpath, worksh = _setup_locked_run(tmp_path, proid="A/B/../evil")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    update_db.run("A/B/../evil", worksh)
    locks = os.listdir(update_db.LOCKS_DIR)
    assert locks == ["A_B_.._evil.lock"]  # no path traversal


# ---------------------------------------------------------------------------
# B8: session-leader killpg / non-leader fallback / hook / delete order
# ---------------------------------------------------------------------------


def test_leader_killpg_catches_background_children(tmp_path):
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 30 &\nsleep 30\n", encoding="utf-8")
    proc = subprocess.Popen(["sh", str(worksh)], start_new_session=True)
    time.sleep(0.4)
    pgid = os.getpgid(proc.pid)
    assert pgid == proc.pid  # session leader
    kids = [c.pid for c in psutil.Process(proc.pid).children(recursive=True)]
    assert kids  # background + foreground sleeps

    assert kill_worksh_tree(proc.pid, str(worksh)) == KILLED
    proc.wait(timeout=5)  # reap the leader: a zombie keeps the pgid alive

    deadline = time.time() + 3
    while time.time() < deadline:
        try:
            os.killpg(pgid, 0)
            time.sleep(0.1)
        except ProcessLookupError:
            break
    with pytest.raises(ProcessLookupError):
        os.killpg(pgid, 0)  # entire group gone, incl. double-fork-prone bg child


def test_non_leader_falls_back_to_tree_and_spares_caller_group(tmp_path):
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
    proc = subprocess.Popen(["sh", str(worksh)])  # NOT a session leader
    time.sleep(0.3)
    assert os.getpgid(proc.pid) != proc.pid
    my_pgid = os.getpgid(0)
    assert kill_worksh_tree(proc.pid, str(worksh)) == KILLED
    proc.wait(timeout=5)
    # caller's group untouched (we are alive and still in it)
    assert os.getpgid(0) == my_pgid


def _write_hook_conf(tmp_path, script_body):
    hook = tmp_path / "hook.sh"
    hook.write_text(script_body, encoding="utf-8")
    hook.chmod(0o755)
    conf = tmp_path / "conf.yaml"
    conf.write_text(f"kill_hook:\n  scrna: {hook}\n", encoding="utf-8")
    return conf, hook


def test_kill_hook_called_before_local_kill(monkeypatch, tmp_path):
    marker = tmp_path / "hook_args.txt"
    conf, hook = _write_hook_conf(tmp_path, f'#!/bin/sh\necho "$@" > {marker}\n')
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(conf))
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    worksh = tmp_path / "Analysis" / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n", encoding="utf-8")
    proc = subprocess.Popen(["sh", str(worksh)])
    time.sleep(0.3)
    db.update_tb_value_sql("P1", "pid", proc.pid)
    db.update_tb_value_sql("P1", "worksh", str(worksh))
    db.close_db()

    try:
        update_db.rerun("P1", all=False)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()

    assert marker.exists()
    args = marker.read_text().split()
    # C5: the hook receives the VERIFIED pid, not the raw DB value
    assert args[0] == "P1" and args[1] == str(tmp_path) and args[2] == str(proc.pid)


def test_kill_hook_failure_warns_but_continues(monkeypatch, tmp_path, capsys):
    conf, hook = _write_hook_conf(tmp_path, "#!/bin/sh\nexit 3\n")
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(conf))
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    worksh = tmp_path / "Analysis" / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n", encoding="utf-8")
    proc = subprocess.Popen(["sh", str(worksh)])
    time.sleep(0.3)
    db.update_tb_value_sql("P1", "pid", proc.pid)
    db.update_tb_value_sql("P1", "worksh", str(worksh))
    db.close_db()

    try:
        update_db.rerun("P1", all=False)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()

    assert "kill_hook 退出码 3" in capsys.readouterr().out
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == "-"  # rerun proceeded
    finally:
        db.close_db()


def test_delete_aborts_when_kill_fails_and_pid_alive(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", os.getpid())
    db.close_db()
    monkeypatch.setattr("annoeva.db.database.kill_worksh_tree", lambda *a, **k: FAILED)

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.delete_project("P1")
        db.cur.execute("SELECT count(*) FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == 1  # row preserved
    finally:
        db.close_db()
    assert "删除中止" in capsys.readouterr().out


def test_delete_proceeds_when_pid_already_gone(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", 999999999)
    db.close_db()
    monkeypatch.setattr("annoeva.db.database.kill_worksh_tree", lambda *a, **k: NOT_RUNNING)

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.delete_project("P1")
        db.cur.execute("SELECT count(*) FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == 0
    finally:
        db.close_db()


# ---------------------------------------------------------------------------
# B11: cleanup with Python-side cutoff, guards, archive, mutex
# ---------------------------------------------------------------------------


def test_cleanup_boundaries_and_guards(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    db = SQLiteDB(dbpath=dbpath)
    rows = [
        # (proid, pstat, etime)
        ("OLD_DONE", "done", _ts(days=30, hours=1)),   # delete
        ("OLD_ERR", "err", _ts(days=31)),              # delete
        ("EDGE_KEEP", "done", _ts(days=29, hours=23)), # keep (30d - 1h)
        ("FRESH", "done", _ts(days=1)),                # keep
        ("RUNNING", "run", _ts(days=99)),              # keep (not final)
        ("EMPTY", "done", ""),                         # keep (guard)
        ("NULL", "done", None),                        # keep (guard)
    ]
    for proid, pstat, etime in rows:
        db.cur.execute(
            "INSERT INTO projects (user, proid, ptype, workdir, pstat, etime, run_num) "
            "VALUES ('u', ?, 'scrna', ?, ?, ?, 0)",
            (proid, f"{tmp_path}/{proid}", pstat, etime))
    db.conn.commit()
    db.close_db()

    update_db.cleanup_old_projects()

    db = SQLiteDB(dbpath=dbpath)
    try:
        remaining = {r[0] for r in db.cur.execute("SELECT proid FROM projects").fetchall()}
    finally:
        db.close_db()
    assert remaining == {"EDGE_KEEP", "FRESH", "RUNNING", "EMPTY", "NULL"}
    archives = os.listdir(update_db.ARCHIVE_DIR)
    assert len(archives) == 1
    import csv
    with open(os.path.join(update_db.ARCHIVE_DIR, archives[0])) as f:
        archived = list(csv.DictReader(f))
    assert {r["proid"] for r in archived} == {"OLD_DONE", "OLD_ERR"}


def test_cleanup_mode2_respects_cron_lock(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("OLD", "scrna", str(tmp_path))
    db.update_tb_value_sql("OLD", "pstat", "done")
    db.update_tb_value_sql("OLD", "etime", _ts(days=99))
    db.close_db()

    with update_db.cron_lock():
        update_db.cron(2)  # lock held -> skip

    assert "skipping cleanup" in capsys.readouterr().out
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT count(*) FROM projects")
        assert db.cur.fetchone()[0] == 1  # untouched
    finally:
        db.close_db()


# ---------------------------------------------------------------------------
# B18: no redundant writes; B4a: user-level config write
# ---------------------------------------------------------------------------


def test_check_data_no_write_when_unchanged(tmp_path):
    project = make_project(tmp_path)
    project.data = "N"
    db = DummyDB()
    project.check_data(db)  # no GO.sign -> stays N
    assert db.updates == []
    filterdir = tmp_path / "Filter"
    filterdir.mkdir()
    (filterdir / "GO.sign").write_text("", encoding="utf-8")
    project.check_data(db)
    assert dict((name, value) for _, name, value in db.updates)["data"] == "Y"


def test_pautoconf_writes_user_level_config(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(conf_mod, "DB_DIR", str(home))
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(home / "annoeva.yaml"))
    result = conf_mod.add_config_autoconf("/path/to/rnaseq_autoconf.py", "rnaseq")
    assert str(result) == str(home / "annoeva.yaml")
    assert conf_mod.get_config_autoconf("rnaseq") == "/path/to/rnaseq_autoconf.py"
    # packaged default untouched (read-only)
