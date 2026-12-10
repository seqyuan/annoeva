"""2.1.1 regression tests: D1,D2,D3,D6,D7,D10,D11 (ruling on review v2.1.0)."""

import json
import os
import time
from types import SimpleNamespace

import pytest

from annoeva import notify
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from annoeva.config import conf as conf_mod
from test_project import DummyDB, make_project


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _enable_webhook(monkeypatch, tmp_path, sent):
    conf = tmp_path / "conf.yaml"
    conf.write_text("webhook:\n  url: https://example.com/hook\n", encoding="utf-8")
    monkeypatch.setattr(notify, "CONF_PATH", str(conf))
    monkeypatch.setattr(notify.urllib.request, "urlopen",
                        lambda *a, **k: sent.append(a) or _Ctx())


# ---------------------------------------------------------------------------
# D1: dedup semantics — new episode alerts, failed send keeps quota
# ---------------------------------------------------------------------------


def test_send_failure_does_not_consume_quota(monkeypatch, tmp_path):
    conf = tmp_path / "conf.yaml"
    conf.write_text("webhook:\n  url: https://example.com/hook\n", encoding="utf-8")
    monkeypatch.setattr(notify, "CONF_PATH", str(conf))
    attempts = []

    def broken(*a, **k):
        attempts.append(1)
        raise OSError("network down")

    monkeypatch.setattr(notify.urllib.request, "urlopen", broken)
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is False
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is False
    assert len(attempts) == 2  # second call still TRIED — quota intact


def test_rerun_clears_dedup_so_new_failure_alerts(monkeypatch, tmp_path):
    sent = []
    _enable_webhook(monkeypatch, tmp_path, sent)
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "err")
    db.close_db()

    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is True
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is False
    update_db.rerun("P1", all=False)  # new attempt (also sends a rerun audit notice, G8)
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is True
    assert len(sent) == 3  # 2 err alerts + 1 rerun audit notification (G8)


def test_done_clears_dedup(monkeypatch, tmp_path):
    sent = []
    _enable_webhook(monkeypatch, tmp_path, sent)
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("echo ok\n", encoding="utf-8")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", os.getpid())
    db.close_db()

    notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log")
    update_db.run("P1", str(worksh))  # succeeds -> done -> clears key
    assert notify.notify_error("P1", "scrna", str(tmp_path), "work", "/no/log") is True


# ---------------------------------------------------------------------------
# D2: crontab READ failure aborts with zero modification
# ---------------------------------------------------------------------------


def test_crontab_read_failure_aborts(monkeypatch, tmp_path, capsys):
    writes = []

    class FakePopen:
        returncode = 1

        def __init__(self, *a, **k):
            pass

        def communicate(self):
            return (b"", b"crontab: permission denied")

    def fake_run(*a, **k):
        writes.append(1)
        raise AssertionError("must not install after a failed read")

    monkeypatch.setattr(conf_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(conf_mod.subprocess, "run", fake_run)
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    assert writes == []
    assert "读取现有 crontab 失败" in capsys.readouterr().err


def test_crontab_no_crontab_is_normal_empty(monkeypatch, tmp_path):
    written = []

    class FakePopen:
        returncode = 1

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
    assert len(written) == 1 and "# annoeva:cron:1" in written[0]


# ---------------------------------------------------------------------------
# D3: one-period-old heartbeat is NORMAL, not a stall
# ---------------------------------------------------------------------------


def test_one_period_old_heartbeat_does_not_alert(monkeypatch, tmp_path):
    from annoeva.paths import SCAN_INTERVAL_SECONDS
    with open(update_db.HEARTBEAT_PATH, "w") as f:
        json.dump({"ts": time.time() - SCAN_INTERVAL_SECONDS, "proid": "", "phase": "pass_end"}, f)
    sent = []
    monkeypatch.setattr(update_db, "notify_text", lambda t: sent.append(t) or True)
    with update_db.cron_lock():
        update_db.cron(1)
    assert sent == []


def test_two_hour_stall_alerts_once(monkeypatch, tmp_path):
    with open(update_db.HEARTBEAT_PATH, "w") as f:
        json.dump({"ts": time.time() - 7200, "proid": "P9", "phase": "autoconf"}, f)
    sent = []
    monkeypatch.setattr(update_db, "notify_text", lambda t: sent.append(t) or True)
    with update_db.cron_lock():
        update_db.cron(1)
        update_db.cron(1)
    assert len(sent) == 1


# ---------------------------------------------------------------------------
# D6: hook fires even with NO local process (SGE orphan scenario)
# ---------------------------------------------------------------------------


def test_hook_called_with_empty_pid_when_no_local_process(monkeypatch, tmp_path):
    marker = tmp_path / "hook_args.txt"
    hook = tmp_path / "hook.sh"
    hook.write_text(f'#!/bin/sh\necho "$@" > {marker}\n', encoding="utf-8")
    hook.chmod(0o755)
    conf = tmp_path / "conf.yaml"
    conf.write_text(f"kill_hook:\n  scrna: {hook}\n", encoding="utf-8")
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(conf))
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", 999999999)  # dead wrapper, SGE jobs alive
    db.close_db()

    update_db.rerun("P1", all=False)

    # E2: the sentinel is '' (kill '' errors), NEVER '0' (kill 0 signals
    # the caller's whole process group). sh echo drops the empty arg, so
    # the marker has exactly 2 fields.
    args = marker.read_text().split()
    assert args == ["P1", str(tmp_path)]


# ---------------------------------------------------------------------------
# D7: getsize race must not skip the project's remaining phases
# ---------------------------------------------------------------------------


def test_check_info_survives_getsize_race(monkeypatch, tmp_path):
    infodir = tmp_path / "info"
    infodir.mkdir()
    (infodir / "info.xlsx").write_bytes(b"data")
    project = make_project(tmp_path)
    project.info = "N"

    def racing_getsize(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr("annoeva.db.project.os.path.getsize", racing_getsize)
    db = DummyDB()
    project.check_info(db)  # must not raise
    assert db.updates == []


# ---------------------------------------------------------------------------
# D10: marker + legacy coexistence produces exactly one line
# ---------------------------------------------------------------------------


def test_marker_and_legacy_coexist_single_line(monkeypatch, tmp_path):
    initial = (
        "*/18 * * * * /old/annoeva cron -m 1\n"
        "*/18 * * * * /usr/local/bin/annoeva cron -m 1   # annoeva:cron:1\n"
        "0 0 1 * * /old/annoeva cron -m 2\n"
    )
    written = []

    class FakePopen:
        returncode = 0

        def __init__(self, *a, **k):
            pass

        def communicate(self):
            return (initial.encode(), b"")

    def fake_run(argv, input=None, capture_output=None, **kw):
        written.append(input.decode())
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(conf_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(conf_mod.subprocess, "run", fake_run)
    conf_mod.cronlist(confpath=str(tmp_path / "annoeva.yaml"),
                      program="/usr/local/bin/annoeva").add_cron()
    assert written[0].count("# annoeva:cron:1") == 1
    assert written[0].count("# annoeva:cron:2") == 1
    assert written[0].count("cron -m 1") == 1


# ---------------------------------------------------------------------------
# D11: stale sign must not verdict a failing run as done
# ---------------------------------------------------------------------------


def test_stale_sign_removed_before_run(monkeypatch, tmp_path):
    from annoeva._utils import decorate_shell
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("exit 1\n", encoding="utf-8")  # failing pipeline
    decorate_shell(str(worksh))  # already decorated -> early return, sign kept
    (tmp_path / "work.sh.sign").write_text("Live_long_and_prosper\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql("P1", "scrna", str(tmp_path))
    db.update_tb_value_sql("P1", "pstat", "run")
    db.update_tb_value_sql("P1", "pid", os.getpid())
    db.close_db()

    update_db.run("P1", str(worksh))

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == "err"  # not 'done' via the stale sign
    finally:
        db.close_db()
