"""2.2.0 regression tests: D5,D8,D9,D12,D13,D14,C26 (ruling on review v2.1.0)."""

import json
import os
import time
from types import SimpleNamespace

import pytest

from annoeva import notify, paths
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.config import conf as conf_mod
from annoeva._utils import cmdline_matches_worksh, cmdline_matches_autoconf
from test_project import DummyDB, make_project

W = "/data/p/Analysis/work.sh"


# ---------------------------------------------------------------------------
# D5: argv-front anchoring — table-driven expectations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cmdline,expected", [
    # impostors: tokens merely mentioned
    (["grep", "annoeva", "run", "-w", W], False),
    (["python", "-c", "import x", "annoeva", "run", "-w", W], False),
    (["vim", W], False),
    (["tail", "-f", W], False),
    # real executor shapes
    (["bash", W], True),
    (["/bin/sh", W], True),
    (["annoeva", "run", "-p", "P1", "-w", W], True),
    # REAL console-script shape: shebang puts the interpreter at argv[0]
    (["/usr/bin/python3", "/prefix/bin/annoeva", "run", "-p", "P1", "-w", W], True),
    (["/usr/bin/python3.11", "-m", "annoeva.scripts.eva", "run", "-p", "P1", "-w", W], True),
    # known edge: bash -c single-string command is not tokenized
    (["bash", "-c", "annoeva run -p P1 -w " + W], False),
])
def test_worksh_executor_shape_table(cmdline, expected):
    assert cmdline_matches_worksh(cmdline, W) is expected


@pytest.mark.parametrize("cmdline,expected", [
    (["grep", "autoconf", "annoeva.scripts.eva", "-p", "P1"], False),
    (["annoeva", "autoconf", "-p", "P1"], True),
    (["/usr/bin/python3", "/prefix/bin/annoeva", "autoconf", "-p", "P1"], True),
    (["/bin/sh", "/tmp/x/annoeva", "autoconf", "-p", "P1"], True),
    (["python3.12", "-m", "annoeva.scripts.eva", "autoconf", "-p", "P1"], True),
    (["annoeva", "autoconf", "-p", "P2"], False),
])
def test_autoconf_executor_shape_table(cmdline, expected):
    assert cmdline_matches_autoconf(cmdline, "P1") is expected


# ---------------------------------------------------------------------------
# D8: stat always shows last-scan summary (the C12/C13 decision data)
# ---------------------------------------------------------------------------


def test_stat_shows_scan_summary(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    SQLiteDB(dbpath=str(tmp_path / "projects.db")).close_db()
    with open(update_db.HEARTBEAT_PATH, "w") as f:
        json.dump({"ts": time.time() - 120, "proid": "", "phase": "pass_end",
                   "projects": 42, "seconds": 12.3}, f)
    update_db.stat(None, all=False)
    out = capsys.readouterr().out
    assert "最后扫描: 2 分钟前" in out
    assert "42 个项目" in out and "12.3s" in out


# ---------------------------------------------------------------------------
# D9: NFS warning reaches the cron side via webhook
# ---------------------------------------------------------------------------


def test_nfs_warning_notifies_on_cron_side(monkeypatch, tmp_path):
    import sys
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(paths, "fs_type", lambda p: "nfs4")
    sent = []
    monkeypatch.setattr(notify, "notify_text_dedup",
                        lambda text, key, win: sent.append((text, key)) or True)
    paths.warn_if_network_fs()
    assert len(sent) == 1
    assert sent[0][1] == "nfs_home" and "网络文件系统" in sent[0][0]


# ---------------------------------------------------------------------------
# D12: relative ANNOEVA_HOME normalized before hitting crontab
# ---------------------------------------------------------------------------


def test_relative_annoeva_home_absolute_in_crontab(monkeypatch, tmp_path):
    monkeypatch.setenv("ANNOEVA_HOME", "relative_data")
    monkeypatch.setattr(conf_mod, "ANNOEVA_HOME",
                        os.path.abspath("relative_data"))
    written = []

    class FakePopen:
        returncode = 0

        def __init__(self, *a, **k):
            pass

        def communicate(self):
            return (b"", b"no crontab for user")

    def fake_run(argv, input=None, capture_output=None, **kw):
        written.append(input.decode())
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(conf_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(conf_mod.subprocess, "run", fake_run)
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    assert f"ANNOEVA_HOME={os.path.abspath('relative_data')}" in written[0]
    assert "ANNOEVA_HOME=relative_data " not in written[0]


def test_paths_normalizes_relative_env(monkeypatch, tmp_path):
    import importlib
    monkeypatch.setenv("ANNOEVA_HOME", "rel_home")
    reloaded = importlib.reload(paths)
    try:
        assert os.path.isabs(reloaded.ANNOEVA_HOME)
        assert reloaded.ANNOEVA_HOME == os.path.abspath("rel_home")
    finally:
        monkeypatch.delenv("ANNOEVA_HOME")
        importlib.reload(paths)


# ---------------------------------------------------------------------------
# D13: workdir UNIQUE conflict is not reported as "proid exists"
# ---------------------------------------------------------------------------


def test_workdir_conflict_message(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    workdir = tmp_path / "proj"
    workdir.mkdir()
    update_db.addproject("P1", "scrna", str(workdir))
    # bypass the realpath precheck to hit the UNIQUE index (concurrency path)
    db = SQLiteDB(dbpath=dbpath)
    monkeypatch.setattr(db, "cur", db.cur)  # keep real cursor
    import sqlite3
    try:
        db.cur.execute(
            "INSERT INTO projects (user, proid, ptype, workdir, pstat, run_num) "
            "VALUES ('u','P2','scrna',?,'-',0)", (str(workdir),))
        db.conn.commit()
        raise AssertionError("index should have rejected")
    except sqlite3.IntegrityError as e:
        assert "workdir" in str(e)
    finally:
        db.close_db()
    # and the CLI-level message branch:
    import annoeva.db.update_db as u
    orig = SQLiteDB.insert_tb_sql

    def race_insert(self, proid, ptype, wd):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: projects.workdir")

    monkeypatch.setattr(SQLiteDB, "insert_tb_sql", race_insert)
    update_db.addproject("P2", "scrna", str(workdir))
    out = capsys.readouterr().out
    assert "目录已被其他项目监控" in out
    assert "rerun -p P2" not in out


# ---------------------------------------------------------------------------
# D14: infinite retry is visible — last attempt age in stat
# ---------------------------------------------------------------------------


def test_stat_shows_autoconf_retry_visibility(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    log = analysis / "autoconf.sh.e"
    log.write_text("some failure\n", encoding="utf-8")
    old = time.time() - 12 * 60
    os.utime(log, (old, old))
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "autoconf", "err")
    db.update_tb_value_sql("P1", "conf_stde", str(log))
    db.close_db()
    update_db.stat("P1", all=False)
    out = capsys.readouterr().out
    assert "持续失败" in out and "最近尝试 12 分钟前" in out


# ---------------------------------------------------------------------------
# C26: broken YAML / illegal value produce readable autoconf errors
# ---------------------------------------------------------------------------


def test_broken_yaml_readable_error(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "annoeva.yaml").write_text("autoconf: [broken\n", encoding="utf-8")
    monkeypatch.setattr(conf_mod, "DB_DIR", str(home))
    with pytest.raises(ValueError, match="配置文件损坏"):
        conf_mod.get_config_autoconf("scrna")


def test_illegal_config_value_readable_error(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "annoeva.yaml").write_text("autoconf:\n  scrna: 123\n", encoding="utf-8")
    monkeypatch.setattr(conf_mod, "DB_DIR", str(home))
    with pytest.raises(ValueError, match="配置值非法"):
        conf_mod.get_config_autoconf("scrna")


def test_autoconf_run_writes_config_error_to_stderr_log(monkeypatch, tmp_path):
    (tmp_path / "Analysis").mkdir()

    def broken_config(ptype):
        raise ValueError("配置文件损坏 /x/annoeva.yaml: ...")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", broken_config)
    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    project.autoconf_run(db)
    updates = dict((n, v) for _, n, v in db.updates)
    assert updates["autoconf"] == "err"
    content = (tmp_path / "Analysis" / "autoconf.sh.e").read_text(encoding="utf-8")
    assert "配置读取失败" in content and "配置文件损坏" in content


# ---------------------------------------------------------------------------
# E-series patch (reviewer follow-up on 2.2.0 batch)
# ---------------------------------------------------------------------------


def test_e2_hook_runs_in_own_session(monkeypatch, tmp_path):
    """Even a rogue 'kill 0' inside the hook cannot reach annoeva's group."""
    hook = tmp_path / "hook.sh"
    hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    hook.chmod(0o755)
    conf = tmp_path / "conf.yaml"
    conf.write_text(f"kill_hook:\n  scrna: {hook}\n", encoding="utf-8")
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(conf))
    captured = {}
    real_run = conf_mod.subprocess.run

    def spy_run(argv, **kw):
        captured.update(kw)
        return real_run(argv, **kw)

    monkeypatch.setattr(conf_mod.subprocess, "run", spy_run)
    conf_mod.run_kill_hook("scrna", "P1", str(tmp_path), "")
    assert captured.get("start_new_session") is True


def test_e4_missing_crontab_binary_is_readable(monkeypatch, tmp_path, capsys):
    def no_crontab(*a, **k):
        raise FileNotFoundError("crontab")

    monkeypatch.setattr(conf_mod.subprocess, "Popen", no_crontab)
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    assert "未找到 crontab 命令" in capsys.readouterr().err


def test_e5_cron_finalized_done_clears_dedup(monkeypatch, tmp_path):
    sent = []
    conf = tmp_path / "conf.yaml"
    conf.write_text("webhook:\n  url: https://example.com/hook\n", encoding="utf-8")
    monkeypatch.setattr(notify, "CONF_PATH", str(conf))

    class _Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(notify.urllib.request, "urlopen",
                        lambda *a, **k: sent.append(a) or _Ctx())
    dbpath = str(tmp_path / "projects.db")
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    (analysis / "work.sh.sign").write_text("Live_long_and_prosper\n", encoding="utf-8")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", 999999999)
    db.close_db()

    notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log")
    # cron-side finalization (check_work_stat), not run()
    db = SQLiteDB(dbpath=dbpath)
    try:
        from annoeva.db.project import Project
        from pandas import read_sql
        pro = Project.from_series(read_sql(
            "SELECT * FROM projects WHERE proid='P1'", con=db.conn).iloc[0])
        pro.check_work_stat(db)
    finally:
        db.close_db()
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is True
    assert len(sent) == 2


def test_e6_invalid_interval_refuses_crontab(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(conf_mod, "SCAN_INTERVAL_SECONDS", 5400)  # */90 invalid
    writes = []
    monkeypatch.setattr(conf_mod.subprocess, "run",
                        lambda *a, **k: writes.append(1))
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    assert writes == []
    assert "非法" in capsys.readouterr().err


def test_e7_crontab_read_pins_lc_all_c(monkeypatch, tmp_path):
    captured = {}

    class FakePopen:
        returncode = 1

        def __init__(self, *a, **k):
            captured.update(k)

        def communicate(self):
            return (b"", b"no crontab for user")

    monkeypatch.setattr(conf_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(conf_mod.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stderr=b""))
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    assert captured.get("env", {}).get("LC_ALL") == "C"


def test_e9_sigkill_permission_error_is_failed(monkeypatch, tmp_path):
    import subprocess as sp
    from annoeva._utils import kill_worksh_tree, FAILED
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n:\n", encoding="utf-8")
    proc = sp.Popen(["sh", str(worksh)], start_new_session=True)
    try:
        time.sleep(0.3)
        import annoeva._utils as u
        real_killpg = os.killpg

        def denied_killpg(pgid, sig):
            if sig == 0:
                return real_killpg(pgid, 0)  # stay "alive" through the grace
            raise PermissionError("not permitted")

        monkeypatch.setattr(u.os, "killpg", denied_killpg)
        monkeypatch.setattr(u, "kill_process_tree", lambda *a, **k: False)
        assert kill_worksh_tree(proc.pid, str(worksh)) == FAILED
    finally:
        proc.kill()
        proc.wait()


def test_e10_null_conf_pid_displays_dash(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))  # conf_pid NULL
    db.close_db()
    update_db.stat("P1", all=False)
    out = capsys.readouterr().out
    assert "conf_pid: -" in out
    assert "conf_pid: None" not in out and "conf_pid: nan" not in out
