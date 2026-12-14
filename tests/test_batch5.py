"""Batch 5 regression tests: C1,C2,C4,C6,C7,C8,C10,C11,C15,C18,C20,C22 (ruling on review v1.4.0)."""

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest

from annoeva import notify
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.config import conf as conf_mod
from annoeva._utils import (cmdline_matches_worksh, generate_shell, decorate_shell,
                            kill_autoconf_worker, KILLED, NOT_RUNNING)
from test_project import DummyDB, make_project


# ---------------------------------------------------------------------------
# C6: executor shape — editors/pagers of work.sh itself must NOT match
# ---------------------------------------------------------------------------


def test_editors_and_pagers_of_worksh_do_not_match(tmp_path):
    w = str(tmp_path / "work.sh")
    assert cmdline_matches_worksh(["vim", w], w) is False
    assert cmdline_matches_worksh(["tail", "-f", w], w) is False
    assert cmdline_matches_worksh(["less", w], w) is False
    assert cmdline_matches_worksh(["grep", "x", w], w) is False
    assert cmdline_matches_worksh(["python", "analyze.py", w], w) is False
    # executors DO match
    assert cmdline_matches_worksh(["sh", w], w) is True
    assert cmdline_matches_worksh(["/bin/bash", w], w) is True
    assert cmdline_matches_worksh(["bash", "-x", w], w) is True
    assert cmdline_matches_worksh(
        ["/usr/local/bin/annoeva", "run", "-p", "X", "-w", w], w) is True
    # non-annoeva process with -w pair does not
    assert cmdline_matches_worksh(["python", "other.py", "-w", w], w) is False


# ---------------------------------------------------------------------------
# C1: atomic script replacement — running interpreter keeps the old inode
# ---------------------------------------------------------------------------


def test_generate_shell_replaces_atomically(tmp_path):
    shell = tmp_path / "work.sh"
    generate_shell(str(shell), "echo v1")
    ino1 = shell.stat().st_ino
    generate_shell(str(shell), "echo v2")
    ino2 = shell.stat().st_ino
    assert ino1 != ino2  # os.replace, not in-place truncation
    assert "echo v2" in shell.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("work.sh.tmp.*"))


def test_autoconf_run_refuses_while_worksh_executing(monkeypatch, tmp_path):
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    worksh = analysis / "work.sh"
    worksh.write_text("#!/bin/sh\nsleep 15\n", encoding="utf-8")
    proc = subprocess.Popen(["sh", str(worksh)])
    try:
        time.sleep(0.3)

        def fail_generate(*a, **k):
            raise AssertionError("must not regenerate while work.sh executes")

        monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda p: "/bin/true")
        monkeypatch.setattr("annoeva.db.project.generate_shell", fail_generate)
        # D4: pre-existing root-cause log must survive the refusal
        (analysis / "autoconf.sh.e").write_text("ROOT CAUSE traceback\n", encoding="utf-8")
        db = DummyDB()
        db.state["autoconf"] = "running"
        project = make_project(tmp_path)
        project.autoconf = "running"
        project.autoconf_run(db)
        updates = dict((name, value) for _, name, value in db.updates)
        assert updates["autoconf"] == "err"
        assert (analysis / "autoconf.sh.e").read_text(encoding="utf-8") == "ROOT CAUSE traceback\n"
        import glob as _glob
        assert _glob.glob(str(analysis / "autoconf_*.e")) == []  # no slot consumed
    finally:
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------------------
# C4: log tail reads only the last 16KB
# ---------------------------------------------------------------------------


def test_log_tail_on_large_file(tmp_path):
    log = tmp_path / "big.e"
    with open(log, "wb") as f:
        chunk = b"x" * 1024 + b"\n"
        for _ in range(30 * 1024):  # ~30MB
            f.write(chunk)
        f.write(b"last line marker\n")
    t0 = time.time()
    tail = notify._read_log_tail(str(log))
    assert "last line marker" in tail
    assert time.time() - t0 < 2  # no full-file read


# ---------------------------------------------------------------------------
# C3: error alert dedup per (proid, stage)
# ---------------------------------------------------------------------------


def test_notify_error_dedup_24h(monkeypatch, tmp_path):
    conf = tmp_path / "conf.yaml"
    conf.write_text("webhook:\n  url: https://example.com/hook\n", encoding="utf-8")
    monkeypatch.setattr(notify, "CONF_PATH", str(conf))
    sent = []
    monkeypatch.setattr(notify.urllib.request, "urlopen",
                        lambda *a, **k: sent.append(a) or _Ctx())
    assert notify.notify_error("P1", "scrna", str(tmp_path), "autoconf", "/no/log") is True
    assert notify.notify_error("P1", "scrna", str(tmp_path), "autoconf", "/no/log") is False
    # different stage is a different key
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is True
    assert len(sent) == 2


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ---------------------------------------------------------------------------
# C8: config merge, never text-append
# ---------------------------------------------------------------------------


def test_conf_post_init_preserves_user_values(tmp_path):
    confpath = tmp_path / "annoeva.yaml"
    confpath.write_text(
        "webhook:\n  url: https://real-hook\nautoconf:\n  scrna: /real/autoconf\n",
        encoding="utf-8")
    conf_mod.cronlist(confpath=str(confpath), program="/usr/local/bin/annoeva")
    import yaml
    conf = yaml.safe_load(confpath.read_text(encoding="utf-8"))
    assert conf["webhook"]["url"] == "https://real-hook"
    assert conf["autoconf"]["scrna"] == "/real/autoconf"
    assert "cronnode" in conf


# ---------------------------------------------------------------------------
# C7: crontab install failure is reported with backup
# ---------------------------------------------------------------------------


def test_crontab_failure_reports_backup(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(conf_mod, "DB_DIR", str(tmp_path))

    class FakePopen:
        returncode = 0

        def __init__(self, *a, **k):
            pass

        def communicate(self):
            return (b"MAILTO=x\n", b"")

    def fake_run(argv, input=None, capture_output=None, **kw):
        return SimpleNamespace(returncode=1, stderr=b"permission denied")

    monkeypatch.setattr(conf_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(conf_mod.subprocess, "run", fake_run)
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    err = capsys.readouterr().err
    assert "crontab 写入失败" in err and "已备份" in err
    assert list(tmp_path.glob("crontab.bak.*"))


# ---------------------------------------------------------------------------
# C10: hostname normalization + refusal alert
# ---------------------------------------------------------------------------


def test_cronnode_short_name_matches_fqdn(monkeypatch, tmp_path):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    monkeypatch.setattr(update_db.socket, "gethostname", lambda: "node01.cluster.local")
    with open(update_db.CONF_PATH, "w") as f:
        f.write("cronnode: node01\n")
    update_db.cron(1)  # must not exit


def test_cronnode_refusal_alerts_once(monkeypatch, tmp_path):
    monkeypatch.setattr(update_db.socket, "gethostname", lambda: "othernode")
    sent = []
    monkeypatch.setattr(update_db, "notify_text_dedup",
                        lambda text, key, win: sent.append(text) or True)
    with open(update_db.CONF_PATH, "w") as f:
        f.write("cronnode: node01\n")
    with pytest.raises(SystemExit):
        update_db.cron(1)
    assert len(sent) == 1 and "cronnode" in sent[0]


# ---------------------------------------------------------------------------
# C11: pass-boundary heartbeat + stat staleness warning
# ---------------------------------------------------------------------------


def test_empty_scan_writes_pass_end(monkeypatch, tmp_path):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    SQLiteDB(dbpath=str(tmp_path / "projects.db")).close_db()
    update_db.update_projects_status()
    with open(update_db.HEARTBEAT_PATH) as f:
        hb = json.load(f)
    assert hb["phase"] == "pass_end"
    assert hb["projects"] == 0
    assert "seconds" in hb


def test_stat_warns_on_stale_heartbeat(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update_db, "DB_PATH", str(tmp_path / "projects.db"))
    with open(update_db.HEARTBEAT_PATH, "w") as f:
        json.dump({"ts": time.time() - 3 * 3600, "proid": "P9", "phase": "autoconf"}, f)
    update_db.stat(None, all=False)
    out = capsys.readouterr().out
    assert "未成功扫描" in out


# ---------------------------------------------------------------------------
# C15: reused pid no longer blocks rerun/delete
# ---------------------------------------------------------------------------


def test_rerun_proceeds_when_pid_reused_by_unrelated(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    # live pytest process: pid exists but is NOT the pipeline
    db.update_tb_value_sql("P1", "pid", os.getpid())
    db.close_db()

    update_db.rerun("P1", all=False)  # must NOT abort

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == "-"
    finally:
        db.close_db()


# ---------------------------------------------------------------------------
# C18 (v2.3.1: size>0 gate removed — existence only)
# ---------------------------------------------------------------------------


def test_check_info_is_existence_only(tmp_path):
    """A 0-byte placeholder counts as ready: projects that need no info sheet
    must be able to `touch info/info.xlsx` and be picked up."""
    infodir = tmp_path / "info"
    infodir.mkdir()
    (infodir / "info.xlsx").write_bytes(b"")
    project = make_project(tmp_path)
    project.info = "N"
    db = DummyDB()
    project.check_info(db)
    assert dict((n, v) for _, n, v in db.updates)["info"] == "Y"


def test_check_info_missing_file_stays_n(tmp_path):
    (tmp_path / "info").mkdir()
    project = make_project(tmp_path)
    project.info = "N"
    db = DummyDB()
    project.check_info(db)
    assert db.updates == []  # still N


# ---------------------------------------------------------------------------
# C20: rerun/delete terminate a live autoconf worker
# ---------------------------------------------------------------------------


def _spawn_fake_worker(proid, tmp_path):
    # D5: argv[0]-anchored entry — an executable named annoeva that sleeps
    fake_bin = tmp_path / "annoeva"
    fake_bin.write_text("#!/bin/sh\nsleep 15\n:\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    return subprocess.Popen(
        [str(fake_bin), "autoconf", "-p", proid],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_kill_autoconf_worker(tmp_path):
    proc = _spawn_fake_worker("P1", tmp_path)
    try:
        time.sleep(0.3)
        assert kill_autoconf_worker("P1") == KILLED
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert kill_autoconf_worker("P1") == NOT_RUNNING


def test_rerun_kills_live_autoconf_worker(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "autoconf", "running")
    db.close_db()
    proc = _spawn_fake_worker("P1", tmp_path)
    try:
        time.sleep(0.3)
        update_db.rerun("P1", all=True)
        proc.wait(timeout=5)  # worker terminated by rerun
        assert proc.poll() is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# ---------------------------------------------------------------------------
# C22: stat -p shows autoconf state and log tail on err
# ---------------------------------------------------------------------------


def test_stat_detail_shows_autoconf_and_tail(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    (analysis / "autoconf.sh.e").write_text("boom traceback line\n", encoding="utf-8")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "autoconf", "err")
    db.close_db()
    update_db.stat("P1", all=False)
    out = capsys.readouterr().out
    assert "autoconf: err" in out and "conf_pid" in out
    assert "boom traceback line" in out
