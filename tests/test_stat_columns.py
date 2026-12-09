# -*- coding: utf-8 -*-
"""`annoeva stat` must show project IDs in full.

The proid column was 27 wide, so anything longer was cut to 24 chars + '...'
— and proid is precisely the string an operator copy-pastes into rerun /
delete / stat -p. Real IDs with a batch suffix crossed that limit.
Column is now 40 (1.5x).
"""
import pytest

from annoeva.db import update_db
from annoeva.db.database import SQLiteDB


LONG_PROID = "XS05KF23080-2026-1209-BATCH-SAMPLE-0012"  # 39 chars, fits 40
OLD_LIMIT_PROID = "XS05KF23080-21-SAMPLE-01AB9"  # 27 = the old limit


def _run_stat(monkeypatch, tmp_path, capsys, proid):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    monkeypatch.setattr(update_db, "HEARTBEAT_PATH", str(tmp_path / "hb.json"))
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.crt_tb_sql()
        db.insert_tb_sql(proid, "scrna", str(tmp_path))
    finally:
        db.close_db()
    update_db.stat(None, all=False)
    return capsys.readouterr().out


def test_proid_beyond_old_width_is_not_truncated(monkeypatch, tmp_path, capsys):
    assert 27 < len(LONG_PROID) <= 40
    out = _run_stat(monkeypatch, tmp_path, capsys, LONG_PROID)
    assert LONG_PROID in out
    assert "..." not in out


def test_proid_at_old_limit_kept_and_columns_aligned(monkeypatch, tmp_path, capsys):
    assert len(OLD_LIMIT_PROID) == 27
    out = _run_stat(monkeypatch, tmp_path, capsys, OLD_LIMIT_PROID)
    assert OLD_LIMIT_PROID in out

    # header / separator / data row all carry the same total width
    body = [l for l in out.splitlines() if l.strip() and not l.startswith("\033")]
    assert len(body) == 3  # header, separator, one row
    assert len({len(l) for l in body}) == 1, [len(l) for l in body]