# -*- coding: utf-8 -*-
"""Exit-code contract: `annoeva run` must exit 1 on err.

Previously _execute_run/run returned None and the CLI always exited 0,
so external schedulers (`annoeva run ... && next-step`) misread failures
as success. Contract now:
  - _execute_run returns the verdict ('done'/'err');
  - run() propagates it; lock refusal returns None (benign no-op);
  - run_cli maps 'err' -> exit 1, everything else -> exit 0.
"""
import os

from click.testing import CliRunner

from annoeva.db import SQLiteDB
from annoeva.db import update_db
from annoeva.scripts import eva


def _setup(tmp_path, monkeypatch, proid="P1"):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("echo ok\n", encoding="utf-8")
    db = SQLiteDB(dbpath=dbpath)
    db.insert_tb_sql(proid, "scrna", str(tmp_path))
    db.update_tb_value_sql(proid, "pstat", "run")
    db.update_tb_value_sql(proid, "pid", os.getpid())
    db.close_db()
    return dbpath, str(worksh)


def test_run_propagates_verdict(monkeypatch, tmp_path):
    _setup(tmp_path, monkeypatch)
    for verdict in ("done", "err"):
        monkeypatch.setattr(update_db, "_execute_run", lambda p, w: verdict)
        assert update_db.run("P1", "unused.sh") == verdict
        assert update_db.run("P1", "unused.sh", force=True) == verdict


def test_run_lock_refusal_returns_none(monkeypatch, tmp_path):
    _setup(tmp_path, monkeypatch)

    def must_not_execute(p, w):
        raise AssertionError("lock refusal must not execute")

    monkeypatch.setattr(update_db, "_execute_run", must_not_execute)
    lockpath = os.path.join(update_db.LOCKS_DIR, "P1.lock")
    with update_db.cron_lock(lockpath) as acquired:
        assert acquired
        assert update_db.run("P1", "unused.sh") is None


def test_run_err_verdict_from_real_execution(monkeypatch, tmp_path):
    dbpath, worksh = _setup(tmp_path, monkeypatch)
    with open(worksh, "w", encoding="utf-8") as f:
        f.write("exit 1\n")  # fails fast; wrapper tail never writes sign
    assert update_db.run("P1", worksh) == "err"
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid='P1'")
        assert db.cur.fetchone()[0] == "err"
    finally:
        db.close_db()


def _invoke_run_cli(monkeypatch, verdict):
    monkeypatch.setattr(eva, "run", lambda p, w, force=False: verdict)
    runner = CliRunner()
    return runner.invoke(eva.main, ["run", "-p", "P1", "-w", "unused.sh"])


def test_run_cli_exits_1_on_err(monkeypatch):
    assert _invoke_run_cli(monkeypatch, "err").exit_code == 1


def test_run_cli_exits_0_on_done(monkeypatch):
    assert _invoke_run_cli(monkeypatch, "done").exit_code == 0


def test_run_cli_exits_0_on_lock_refusal(monkeypatch):
    # None = nothing executed; kept at 0 for backward compatibility.
    assert _invoke_run_cli(monkeypatch, None).exit_code == 0