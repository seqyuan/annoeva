# -*- coding: utf-8 -*-
"""v2.2.7 G6/G7 — the orphaned-executor root cause and the err ruling.

G6: rerun/delete must attempt the identity-verified kill REGARDLESS of
    pstat. An 'err' row can still have a live (hung) executor — guarding
    the kill on pstat=='run' skipped it and orphaned the process while
    resetting state to '-' (the exact field incident). Also: AccessDenied
    on the recorded pid is REFUSED -> FAILED (abort), never NOT_RUNNING.
G7: work-side launch failure -> err (covered in test_225 F1/G7 rewrite).
"""
import psutil

from annoeva import _utils
from annoeva.db import update_db
from annoeva.db import database

from test_225 import _seed, _read


# ---------------------------------------------------------------- G6 rerun
def test_g6_rerun_attempts_kill_on_err(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="err", worksh=str(tmp_path / "work.sh"))
    calls = []
    monkeypatch.setattr(update_db, "resolve_worksh_pid", lambda *a, **k: 0)
    monkeypatch.setattr(update_db, "kill_worksh_tree",
                        lambda *a, **k: calls.append(a) or _utils.KILLED)
    assert update_db.rerun("P1", all=False) is True
    assert len(calls) == 1            # kill attempted even though pstat='err'
    assert _read(dbpath, "pstat") == "-"


def test_g6_rerun_aborts_on_failed_kill_for_err(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="err", worksh=str(tmp_path / "work.sh"))
    monkeypatch.setattr(update_db, "resolve_worksh_pid", lambda *a, **k: 0)
    monkeypatch.setattr(update_db, "kill_worksh_tree", lambda *a, **k: _utils.FAILED)
    assert update_db.rerun("P1", all=False) is False
    assert _read(dbpath, "pstat") == "err"   # abort must not reset state


# ---------------------------------------------------------------- G6 delete
def test_g6_delete_attempts_kill_on_err(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="err", worksh=str(tmp_path / "work.sh"))
    calls = []
    monkeypatch.setattr(database, "resolve_worksh_pid", lambda *a, **k: 0)
    monkeypatch.setattr(database, "kill_worksh_tree",
                        lambda *a, **k: calls.append(a) or _utils.KILLED)
    assert update_db.dele("P1") is True
    assert len(calls) == 1            # no untracked orphan left behind
    assert _read(dbpath, "pstat") is None   # row gone


# ---------------------------------------------------------------- G6 AccessDenied
def test_g6_accessdenied_is_failed_not_not_running(monkeypatch):
    def denied(pid):
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(_utils.psutil, "Process", denied)
    assert _utils.resolve_worksh_pid(123, "/x/work.sh") == _utils.REFUSED
    # 'could not verify' must abort, not be mistaken for 'nothing running'
    assert _utils.kill_worksh_tree(123, "/x/work.sh") == _utils.FAILED


# ---------------------------------------------------------------- G8 rerun notify
def _rerun_spies(monkeypatch, kill_result):
    monkeypatch.setattr(update_db, "resolve_worksh_pid", lambda *a, **k: 0)
    monkeypatch.setattr(update_db, "kill_worksh_tree", lambda *a, **k: kill_result)
    sent = []
    monkeypatch.setattr(update_db, "notify_text",
                        lambda t, *a, **k: sent.append(t) or True)
    return sent


def test_g8_rerun_success_notifies(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="err", worksh=str(tmp_path / "work.sh"))
    sent = _rerun_spies(monkeypatch, _utils.KILLED)
    assert update_db.rerun("P1", all=False) is True
    assert len(sent) == 1
    assert "rerun" in sent[0] and "P1" in sent[0] and "err" in sent[0]


def test_g8_rerun_all_mode_label(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="err", worksh=str(tmp_path / "work.sh"))
    sent = _rerun_spies(monkeypatch, _utils.KILLED)
    assert update_db.rerun("P1", all=True) is True
    assert len(sent) == 1 and "--all" in sent[0]


def test_g8_rerun_abort_is_silent(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath, pstat="err", worksh=str(tmp_path / "work.sh"))
    sent = _rerun_spies(monkeypatch, _utils.FAILED)
    assert update_db.rerun("P1", all=False) is False
    assert sent == []                 # no action taken -> no notification
