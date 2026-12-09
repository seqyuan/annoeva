# -*- coding: utf-8 -*-
"""rerun() must not leave worker identity or a self-inflicted 'running' state.

Two defects closed here, both invisible on the happy path:

1. conf_pid was never reset by rerun(), so `stat -p` displayed the previous
   config worker's pid — a pid that has nothing to do with the project —
   until the next claim happened to overwrite it.

2. `rerun -p ID` (without -a) on a project whose autoconf was mid-flight
   killed the worker but left autoconf='running'. The next scan then probed
   a dead pid, judged 'err', and fired a FIRST-err alert for a state rerun
   itself created (the D1 pattern: a defense that manufactures the alarm).
"""
import os

import pytest

from annoeva.db import update_db
from annoeva.db.database import SQLiteDB


def _seed(dbpath, *, autoconf="N", conf_pid=0, pstat="-", worksh=None):
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.crt_tb_sql()
        db.insert_tb_sql("P1", "scrna", os.path.dirname(dbpath))
        db.update_tb_value_sql("P1", "autoconf", autoconf)
        db.update_tb_value_sql("P1", "pstat", pstat)
        db.update_tb_value_sql("P1", "conf_pid", conf_pid)
        if worksh:
            db.update_tb_value_sql("P1", "worksh", worksh)
    finally:
        db.close_db()


def _read(dbpath, column):
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute(f"SELECT {column} FROM projects WHERE proid='P1'")
        return db.cur.fetchone()[0]
    finally:
        db.close_db()


def test_rerun_all_clears_conf_pid(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    _seed(dbpath, autoconf="err", conf_pid=4242)

    update_db.rerun("P1", all=True)

    assert _read(dbpath, "conf_pid") == 0
    assert _read(dbpath, "autoconf") == "N"


def test_rerun_plain_also_clears_conf_pid(monkeypatch, tmp_path):
    """Without -a autoconf keeps its value — but the pid must still go."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    _seed(dbpath, autoconf="Y", conf_pid=4242)

    update_db.rerun("P1", all=False)

    assert _read(dbpath, "conf_pid") == 0
    assert _read(dbpath, "autoconf") == "Y"  # configuration is kept


def test_rerun_plain_resets_orphaned_running_autoconf(monkeypatch, tmp_path):
    """A killed config worker must not leave autoconf='running' behind.

    No matching worker exists on this machine -> kill_autoconf_worker
    returns NOT_RUNNING (not FAILED), rerun proceeds, and the state must
    fall back to 'N' instead of being judged 'err' on the next scan.
    """
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    _seed(dbpath, autoconf="running", conf_pid=999999999)

    update_db.rerun("P1", all=False)

    assert _read(dbpath, "autoconf") == "N"
    assert _read(dbpath, "conf_pid") == 0