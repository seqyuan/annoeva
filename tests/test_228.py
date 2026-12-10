# -*- coding: utf-8 -*-
"""v2.2.7 H3/H5 — close the last unguarded writes to pstat/pid.

H5: at_sh_v2 records the launch guarded on the claim. A concurrent rerun can
    reset pstat to '-' inside the open()+Popen window; the old blind writes
    then produced pstat='-' with pid/stime set — a live wrapper the scan
    never examines (it tracks pstat='run'), and the next pass spawned a
    second one. On revocation the wrapper we just spawned is killed.
H3: check_work_stat's pid adoption is guarded too, so a stale snapshot
    cannot stamp a pid onto a row rerun reset to '-'.
"""
from annoeva import _utils
import annoeva.db.project as project_mod

from test_225 import _seed, _read, _load


class _FakeProc:
    def __init__(self, pid=424242):
        self.pid = pid
        self.terminated = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def _launch_env(monkeypatch, tmp_path, db, on_popen=None):
    """Prepare at_sh_v2's prerequisites; on_popen runs inside Popen()."""
    analysis = tmp_path / "Analysis"
    analysis.mkdir(exist_ok=True)
    (analysis / "work.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    proc = _FakeProc()

    def fake_popen(*a, **k):
        if on_popen:
            on_popen()
        return proc

    monkeypatch.setattr(project_mod, "get_annoeva_argv",
                        lambda: ["/usr/bin/annoeva"])
    monkeypatch.setattr(project_mod.subprocess, "Popen", fake_popen)
    killed = []
    monkeypatch.setattr(project_mod, "kill_worksh_tree",
                        lambda pid, w, **k: killed.append((pid, w)) or _utils.KILLED)
    return proc, killed


# ---------------------------------------------------------------- H5
def test_h5_claim_revoked_writes_no_fields_and_kills(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, autoconf="Y", pstat="-")
    pro, db = _load(dbpath)
    try:
        def rerun_lands():
            # Exactly the reported window: rerun resets the row between the
            # claim and the launch recording.
            db.update_tb_value_sql("P1", "pstat", "-")
            db.update_tb_value_sql("P1", "pid", 0)
            db.update_tb_value_sql("P1", "stime", "")
            db.conn.commit()

        proc, killed = _launch_env(monkeypatch, tmp_path, db, on_popen=rerun_lands)
        pro.at_sh_v2(db)

        assert _read(dbpath, "pstat") == "-"
        assert _read(dbpath, "pid") in (0, None)     # not stamped
        assert _read(dbpath, "stime") in ("", None)  # not stamped
        assert killed and killed[0][0] == proc.pid   # the orphan is removed
    finally:
        db.close_db()


def test_h5_normal_launch_records_fields(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, autoconf="Y", pstat="-")
    pro, db = _load(dbpath)
    try:
        proc, killed = _launch_env(monkeypatch, tmp_path, db)
        pro.at_sh_v2(db)
        assert _read(dbpath, "pstat") == "run"
        assert _read(dbpath, "pid") == proc.pid
        assert _read(dbpath, "stime")
        assert killed == []                          # nothing to clean up
    finally:
        db.close_db()


# ---------------------------------------------------------------- H3
def test_h3_pid_not_stamped_on_dash_row(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, pstat="run", pid=100)
    pro, db = _load(dbpath)                          # snapshot: run / pid=100
    try:
        db.update_tb_value_sql("P1", "pstat", "-")   # rerun reset landed
        db.update_tb_value_sql("P1", "pid", 0)
        db.conn.commit()
        monkeypatch.setattr(pro, "_process_matches_worksh", lambda p, w: False)
        monkeypatch.setattr(pro, "_find_running_worksh_pid", lambda w: 200)
        pro.check_work_stat(db)
        assert _read(dbpath, "pstat") == "-"
        assert _read(dbpath, "pid") in (0, None)     # guard held
    finally:
        db.close_db()


def test_h3_pid_still_adopted_while_running(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    _seed(dbpath, pstat="run", pid=100)
    pro, db = _load(dbpath)
    try:
        monkeypatch.setattr(pro, "_process_matches_worksh", lambda p, w: False)
        monkeypatch.setattr(pro, "_find_running_worksh_pid", lambda w: 200)
        pro.check_work_stat(db)
        assert _read(dbpath, "pstat") == "run"
        assert _read(dbpath, "pid") == 200           # normal adoption intact
    finally:
        db.close_db()
