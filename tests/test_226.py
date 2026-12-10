# -*- coding: utf-8 -*-
"""v2.2.6 review fix batch (G-series) — one falsifiable assertion per fix.

G1: etime records the END of the run, not the start (regression introduced
    by the F6 restructure: `now` had moved before Popen; every existing
    test only asserted pstat, so the regression passed all-green).
G2: the not-finalized notice is cause-agnostic (--force overlap / deleted
    row are not 'manual execution').
G3: rerun clears '{proid}:launch' too — same D1 "new episode" rule as
    :work and :autoconf.
"""
import os
import time as time_mod
from datetime import datetime

from annoeva.db import update_db
import annoeva.notify as notify_mod

from test_225 import _seed, _read


def _make_slow_worksh(tmp_path, seconds=2):
    """Pre-decorated (finish_string present -> decorate is a no-op).
    The sleep runs in SHELL — patching Python's time.sleep cannot skip it."""
    worksh = str(tmp_path / "work.sh")
    with open(worksh, "w") as f:
        f.write("#!/bin/bash\n# Live_long_and_prosper\n"
                f"sleep {seconds}\n"
                f"echo Live_long_and_prosper > {worksh}.sign\n")
    return worksh


# ---------------------------------------------------------------- G1
def test_g1_etime_is_the_end_not_the_start(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _make_slow_worksh(tmp_path, seconds=2)
    _seed(dbpath, pstat="run", pid=os.getpid(), worksh=worksh)
    # Only Python's settle-sleep is skipped; the shell sleep is real.
    monkeypatch.setattr(time_mod, "sleep", lambda s: None)

    t0 = datetime.now()
    assert update_db._execute_run("P1", worksh) == "done"
    etime = datetime.strptime(_read(dbpath, "etime"), "%Y-%m-%d %H:%M:%S")
    # The script slept 2s: an END timestamp is >= t0+1s (1s tolerance for
    # strftime truncation); a START timestamp would be < t0+1s.
    assert (etime - t0).total_seconds() >= 1, (
        f"etime={etime} looks like the START of the run (t0={t0})")


# ---------------------------------------------------------------- G2
def test_g2_notice_is_cause_agnostic(monkeypatch, tmp_path, capsys):
    """pid mismatch (e.g. --force overlap): the wrapper is NOT manual,
    the notice must not claim it is."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = _make_slow_worksh(tmp_path, seconds=0)
    _seed(dbpath, pstat="run", pid=999999999, worksh=worksh)  # not our pid
    monkeypatch.setattr(time_mod, "sleep", lambda s: None)

    assert update_db._execute_run("P1", worksh) == "done"
    out = capsys.readouterr().out
    assert "未写入项目状态" in out
    assert "项目状态已变更" in out          # lists non-manual causes too
    assert _read(dbpath, "pstat") == "run"  # never clobbered


# ---------------------------------------------------------------- G3
def test_g3_rerun_clears_launch_dedup(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    _seed(dbpath)
    # A launch alert was already sent within the hour.
    notify_mod._dedup_record("P1:launch")
    assert "P1:launch" in notify_mod._dedup_load()

    assert update_db.rerun("P1", all=False) is True
    state = notify_mod._dedup_load()
    assert "P1:launch" not in state   # new attempt -> fresh alert quota
    assert "P1:work" not in state and "P1:autoconf" not in state
