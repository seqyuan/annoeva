# -*- coding: utf-8 -*-
"""Sign reconcile (maintainer ruling): plain rerun trusts work.sh.sign.

Without --all, an existing work.sh.sign is authoritative completion
evidence — written by the pipeline tail OR created by an operator during
an offline handover (even while steps are still finishing elsewhere).
rerun then marks done directly: no kill, no kill_hook, no log deletion,
no rerun. --all keeps the full-reset semantics INCLUDING sign removal
(stale-sign false-done defense for the explicit full-rerun path).
"""
import os
from datetime import datetime

import pytest

from annoeva.db import update_db
import annoeva.notify as notify_mod

from test_225 import _seed, _read


def _no_kill(monkeypatch):
    """Any kill/hook attempt in the sign branch is a contract violation."""
    def forbidden(*a, **k):
        raise AssertionError("sign->done must not kill or invoke hooks")
    monkeypatch.setattr(update_db, "kill_worksh_tree", forbidden)
    monkeypatch.setattr(update_db, "kill_autoconf_worker", forbidden)
    monkeypatch.setattr(update_db, "run_kill_hook", forbidden)


def _signed(tmp_path, mtime=None):
    worksh = str(tmp_path / "work.sh")
    with open(worksh, "w") as f:
        f.write("#!/bin/bash\n")
    sign = worksh + ".sign"
    with open(sign, "w") as f:
        f.write("Live_long_and_prosper\n")
    if mtime is not None:
        os.utime(sign, (mtime, mtime))
    # evidence that must survive the reconcile
    with open(worksh + ".o", "w") as f:
        f.write("old stdout\n")
    with open(worksh + ".e", "w") as f:
        f.write("old stderr\n")
    return worksh


@pytest.mark.parametrize("pstat", ["err", "run", "-"])
def test_sign_marks_done_without_kill_or_rerun(monkeypatch, tmp_path, pstat):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _no_kill(monkeypatch)
    sent = []
    monkeypatch.setattr(update_db, "notify_text",
                        lambda t, *a, **k: sent.append(t) or True)
    ts = datetime(2026, 12, 10, 18, 30, 0).timestamp()
    worksh = _signed(tmp_path, mtime=ts)
    _seed(dbpath, pstat=pstat, worksh=worksh)
    notify_mod._dedup_record("P1:work")

    assert update_db.rerun("P1", all=False) is True

    assert _read(dbpath, "pstat") == "done"
    assert _read(dbpath, "etime") == "2026-12-10 18:30:00"  # sign mtime
    assert os.path.isfile(worksh + ".sign")                 # kept
    assert os.path.isfile(worksh + ".o")                    # evidence kept
    assert os.path.isfile(worksh + ".e")
    assert "P1:work" not in notify_mod._dedup_load()        # fresh err quota
    assert len(sent) == 1 and "rerun→done" in sent[0] and "P1" in sent[0]


def test_sign_on_done_project_is_noop(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _no_kill(monkeypatch)
    sent = []
    monkeypatch.setattr(update_db, "notify_text",
                        lambda t, *a, **k: sent.append(t) or True)
    worksh = _signed(tmp_path)
    _seed(dbpath, pstat="done", worksh=worksh, etime="2026-01-01 00:00:00")

    assert update_db.rerun("P1", all=False) is True
    assert _read(dbpath, "pstat") == "done"
    assert _read(dbpath, "etime") == "2026-01-01 00:00:00"  # nothing rewritten
    assert sent == []


def test_sign_mtime_unreadable_falls_back_to_now(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _no_kill(monkeypatch)
    worksh = _signed(tmp_path)
    _seed(dbpath, pstat="err", worksh=worksh)

    def denied(path):
        raise OSError("ESTALE")
    monkeypatch.setattr(update_db.os.path, "getmtime", denied)

    assert update_db.rerun("P1", all=False) is True
    assert _read(dbpath, "pstat") == "done"
    etime = _read(dbpath, "etime")
    assert etime.startswith(datetime.now().strftime("%Y-%m-%d"))


def test_all_still_removes_sign_and_resets(monkeypatch, tmp_path):
    """--all is an explicit full rerun: sign reconcile does NOT apply."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _signed(tmp_path)
    _seed(dbpath, pstat="err", worksh=worksh)

    assert update_db.rerun("P1", all=True) is True
    assert _read(dbpath, "pstat") == "-"
    assert _read(dbpath, "autoconf") == "N"
    assert not os.path.isfile(worksh + ".sign")


def test_plain_without_sign_still_resets(monkeypatch, tmp_path):
    """No sign -> the original reset path (cron reruns work.sh)."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = str(tmp_path / "work.sh")
    with open(worksh, "w") as f:
        f.write("#!/bin/bash\n")
    _seed(dbpath, pstat="err", worksh=worksh)

    assert update_db.rerun("P1", all=False) is True
    assert _read(dbpath, "pstat") == "-"
    assert _read(dbpath, "run_num") == 2
