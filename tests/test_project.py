from pathlib import Path
from types import SimpleNamespace

import pytest

from annoeva.db.project import Project
from annoeva.db.database import SQLiteDB
from annoeva.db import update_db


class DummyDB:
    def __init__(self):
        self.updates = []
        self.conn = SimpleNamespace(commit=lambda: None)
        self.cur = SimpleNamespace(execute=self._execute, fetchone=self.fetchone, rowcount=0)
        self.current_pstat = "run"
        self.state = {"pstat": "-", "autoconf": "N"}
        self.claim_result = None  # None = simulate real atomic claim

    def update_tb_value_sql(self, proid, name, value):
        self.updates.append((proid, name, value))
        self.state[name] = value
        if name == "pstat":
            self.current_pstat = value

    def finalize_autoconf_sql(self, proid, value, pid):
        if self.state.get("autoconf") != "running":
            return False
        self.update_tb_value_sql(proid, "autoconf", value)
        return True

    def claim_tb_value_sql(self, proid, name, new_value, expected_values):
        if self.claim_result is not None:
            return self.claim_result
        if self.state.get(name) not in expected_values:
            return False
        self.update_tb_value_sql(proid, name, new_value)
        return True

    def fetchone(self):
        return (self.current_pstat,)

    def _execute(self, sql, params=()):
        """F2: faithfully emulate the ownership-guarded UPDATEs — conditional
        on current state, rowcount-reporting. Other statements are no-ops
        (SELECTs are served by fetchone)."""
        sql = " ".join(sql.split())
        self.cur.rowcount = 0
        if sql == ("UPDATE projects SET pstat = ?, etime = ? "
                   "WHERE proid = ? AND pstat = 'run'"):
            if self.state.get("pstat") == "run":
                value, etime, proid = params
                self.update_tb_value_sql(proid, "pstat", value)
                self.update_tb_value_sql(proid, "etime", etime)
                self.cur.rowcount = 1
        elif sql == ("UPDATE projects SET pstat = '-' WHERE proid = ? AND pstat = 'run'"):
            if self.state.get("pstat") == "run":
                self.update_tb_value_sql(params[0], "pstat", "-")
                self.cur.rowcount = 1
        elif sql == ("UPDATE projects SET pid = ? WHERE proid = ? AND pstat = 'run'"):
            # H3: guarded pid adoption in check_work_stat
            if self.state.get("pstat") == "run":
                self.update_tb_value_sql(params[1], "pid", params[0])
                self.cur.rowcount = 1
        elif sql == ("UPDATE projects SET pid = ?, p_args = ?, worksh = ?, stime = ? "
                     "WHERE proid = ? AND pstat = 'run'"):
            # H5: guarded launch recording in at_sh_v2
            if self.state.get("pstat") == "run":
                pid, p_args, worksh, stime, proid = params
                self.update_tb_value_sql(proid, "pid", pid)
                self.update_tb_value_sql(proid, "p_args", p_args)
                self.update_tb_value_sql(proid, "worksh", worksh)
                self.update_tb_value_sql(proid, "stime", stime)
                self.cur.rowcount = 1
        elif sql == ("UPDATE projects SET autoconf = 'N' "
                     "WHERE proid = ? AND autoconf = 'running'"):
            if self.state.get("autoconf") == "running":
                self.update_tb_value_sql(params[0], "autoconf", "N")
                self.cur.rowcount = 1


def make_project(workdir):
    return Project(
        user="tester",
        proid="P001",
        ptype="scrna",
        workdir=str(workdir),
        dirstat="Y",
        info="Y",
        data="Y",
        autoconf="Y",
        worksh="",
        pid=0,
        p_args="",
        stime="",
        etime="",
        pstat="-",
        run_num=0,
    )


def test_at_sh_v2_tracks_annoeva_run_process(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    worksh = analysis_dir / "work.sh"
    worksh.write_text("#!/bin/sh\n", encoding="utf-8")

    popen_calls = []

    class FakePopen:
        pid = 4321

        def __init__(self, *args, **kwargs):
            popen_calls.append((args, kwargs))

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", FakePopen)

    db = DummyDB()
    make_project(tmp_path).at_sh_v2(db)

    expected_command = [
        "/usr/local/bin/annoeva",
        "run",
        "-p",
        "P001",
        "-w",
        str(worksh),
    ]
    args, kwargs = popen_calls[0]
    assert args == (expected_command,)
    assert "shell" not in kwargs
    assert dict((name, value) for _, name, value in db.updates)["pid"] == 4321
    assert dict((name, value) for _, name, value in db.updates)["p_args"] == " ".join(expected_command)
    assert dict((name, value) for _, name, value in db.updates)["worksh"] == str(worksh)
    assert dict((name, value) for _, name, value in db.updates)["pstat"] == "run"


def test_autoconf_exe_writes_stdout_and_stderr_files(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    autoconf_sh = analysis_dir / "autoconf.sh"

    def fake_generate_shell(shell, content):
        autoconf_sh.write_text(
            "#!/bin/sh\n"
            "echo autoconf stdout\n"
            "echo autoconf stderr 1>&2\n"
            "echo Live_long_and_prosper 1>&2\n"
            f"echo Live_long_and_prosper > {autoconf_sh}.sign\n",
            encoding="utf-8",
        )

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)

    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    project.run_num = 1

    project.autoconf_run(db)

    assert (analysis_dir / "autoconf.sh.o").read_text(encoding="utf-8") == "autoconf stdout\n"
    assert (analysis_dir / "autoconf.sh.e").read_text(encoding="utf-8") == (
        "autoconf stderr\nLive_long_and_prosper\n"
    )
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "Y"
    assert updates["conf_stde"] == str(analysis_dir / "autoconf.sh.e")


def test_autoconf_exe_writes_output_files_when_program_is_missing(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: None)

    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"

    project.autoconf_run(db)

    assert (analysis_dir / "autoconf.sh.o").read_text(encoding="utf-8") == ""
    assert (analysis_dir / "autoconf.sh.e").read_text(encoding="utf-8") == (
        "autoconf program not found!\n"
    )
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "err"
    assert updates["conf_stde"] == str(analysis_dir / "autoconf.sh.e")


def test_check_work_stat_marks_err_when_pid_is_missing_without_sign(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    project = make_project(tmp_path)
    project.pstat = "run"
    project.pid = 987654
    db = DummyDB()
    db.state["pstat"] = "run"  # F2: the guarded UPDATE requires a 'run' row

    monkeypatch.setattr("annoeva.db.project.WORK_STAT_FINALIZE_GRACE_SECONDS", 0)
    monkeypatch.setattr(project, "_process_matches_worksh", lambda pid, worksh: False)
    monkeypatch.setattr(project, "_find_running_worksh_pid", lambda worksh: 0)

    project.check_work_stat(db)

    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["pstat"] == "err"
    assert updates["etime"]


def test_check_work_stat_keeps_run_when_matching_work_process_exists(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    project = make_project(tmp_path)
    project.pstat = "run"
    project.pid = 987654
    db = DummyDB()
    db.state["pstat"] = "run"  # H3: the guarded pid adoption needs a 'run' row

    monkeypatch.setattr(project, "_process_matches_worksh", lambda pid, worksh: False)
    monkeypatch.setattr(project, "_find_running_worksh_pid", lambda worksh: 1234)

    project.check_work_stat(db)

    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["pid"] == 1234
    assert "pstat" not in updates


def test_check_work_stat_does_not_overwrite_executor_final_status(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    project = make_project(tmp_path)
    project.pstat = "run"
    project.pid = 987654
    db = DummyDB()
    db.current_pstat = "done"

    monkeypatch.setattr("annoeva.db.project.WORK_STAT_FINALIZE_GRACE_SECONDS", 0)
    monkeypatch.setattr(project, "_process_matches_worksh", lambda pid, worksh: False)
    monkeypatch.setattr(project, "_find_running_worksh_pid", lambda worksh: 0)

    project.check_work_stat(db)

    assert "pstat" not in dict((name, value) for _, name, value in db.updates)


def test_check_work_stat_marks_done_when_sign_exists_after_pid_exits(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    (analysis_dir / "work.sh.sign").write_text("Live_long_and_prosper\n", encoding="utf-8")
    project = make_project(tmp_path)
    project.pstat = "run"
    project.pid = 987654
    db = DummyDB()
    db.state["pstat"] = "run"  # F2: the guarded UPDATE requires a 'run' row

    monkeypatch.setattr(project, "_process_matches_worksh", lambda pid, worksh: False)
    monkeypatch.setattr(project, "_find_running_worksh_pid", lambda worksh: 0)

    project.check_work_stat(db)

    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["pstat"] == "done"
    assert updates["etime"]


# ---------------------------------------------------------------------------
# Race-condition regressions: manual `cron -m 1` vs crontab `cron -m 1`
# ---------------------------------------------------------------------------


def test_at_sh_v2_does_not_launch_when_claim_fails(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    (analysis_dir / "work.sh").write_text("#!/bin/sh\n", encoding="utf-8")

    def fail_popen(*args, **kwargs):
        raise AssertionError("work.sh must not be launched when the claim fails")

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", fail_popen)

    db = DummyDB()
    db.claim_result = False  # another cron pass already claimed '-' -> 'run'
    make_project(tmp_path).at_sh_v2(db)

    assert db.updates == []


def test_at_sh_v2_launch_failure_is_err(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    (analysis_dir / "work.sh").write_text("#!/bin/sh\n", encoding="utf-8")

    def broken_popen(*args, **kwargs):
        raise OSError("spawn failed")

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", broken_popen)

    db = DummyDB()
    with pytest.raises(OSError):
        make_project(tmp_path).at_sh_v2(db)

    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["pstat"] == "err"  # G7: launch failure -> err, no auto-retry
    assert updates["etime"]


def _run_autoconf_with_script(monkeypatch, tmp_path, script_body):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir(exist_ok=True)
    autoconf_sh = analysis_dir / "autoconf.sh"

    def fake_generate_shell(shell, content):
        # mirror real generate_shell: wipe stale autoconf.sh.* (incl. sign)
        import glob as _glob
        for f in _glob.glob(str(autoconf_sh) + ".*"):
            import os
            os.remove(f)
        autoconf_sh.write_text(script_body, encoding="utf-8")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)

    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    project.run_num = 1
    project.autoconf_run(db)
    return db, analysis_dir


def test_autoconf_success_survives_late_stderr_noise(monkeypatch, tmp_path):
    # Old penultimate-line stderr parsing flipped this to 'err'.
    db, analysis_dir = _run_autoconf_with_script(
        monkeypatch, tmp_path,
        "#!/bin/sh\n"
        "echo Live_long_and_prosper 1>&2\n"
        f"echo Live_long_and_prosper > {tmp_path}/Analysis/autoconf.sh.sign\n"
        "echo late async warning 1>&2\n",
    )
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "Y"


def test_autoconf_marker_without_sign_is_err(monkeypatch, tmp_path):
    # Marker text in stderr alone (e.g. printed by the program before a
    # later failure) must NOT count as success: only the sign file does.
    db, _ = _run_autoconf_with_script(
        monkeypatch, tmp_path,
        "#!/bin/sh\n"
        "echo Live_long_and_prosper 1>&2\n"
        "exit 1\n",
    )
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "err"


def test_autoconf_retry_preserves_previous_logs(monkeypatch, tmp_path):
    import glob as _glob

    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    (analysis_dir / "autoconf.sh.o").write_text("attempt1 stdout\n", encoding="utf-8")
    (analysis_dir / "autoconf.sh.e").write_text("attempt1 traceback\n", encoding="utf-8")

    db, analysis_dir = _run_autoconf_with_script(
        monkeypatch, tmp_path,
        "#!/bin/sh\n"
        "echo attempt2 stdout\n"
        f"echo Live_long_and_prosper > {tmp_path}/Analysis/autoconf.sh.sign\n",
    )

    rotated_o = _glob.glob(str(analysis_dir / "autoconf_*.o"))
    rotated_e = _glob.glob(str(analysis_dir / "autoconf_*.e"))
    assert len(rotated_o) == 1 and len(rotated_e) == 1
    with open(rotated_o[0], encoding="utf-8") as f:
        assert f.read() == "attempt1 stdout\n"
    with open(rotated_e[0], encoding="utf-8") as f:
        assert f.read() == "attempt1 traceback\n"
    assert (analysis_dir / "autoconf.sh.o").read_text(encoding="utf-8") == "attempt2 stdout\n"
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "Y"


def test_autoconf_log_history_is_capped(monkeypatch, tmp_path):
    import glob as _glob
    from annoeva.db.project import AUTOCONF_LOG_HISTORY

    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    # 12 old rotated .o files + a current .o to rotate -> 13, capped to 10.
    # Timestamps are relative to now so today's rotation always sorts last.
    import datetime as _dt
    old_names = []
    for days_ago in range(12, 0, -1):
        ts = (_dt.datetime.now() - _dt.timedelta(days=days_ago)).strftime("%Y%m%d_%H%M%S")
        name = f"autoconf_{ts}.o"
        old_names.append(name)
        (analysis_dir / name).write_text("old\n", encoding="utf-8")
    (analysis_dir / "autoconf.sh.o").write_text("latest attempt\n", encoding="utf-8")

    _run_autoconf_with_script(
        monkeypatch, tmp_path,
        "#!/bin/sh\n"
        f"echo Live_long_and_prosper > {tmp_path}/Analysis/autoconf.sh.sign\n",
    )

    remaining = sorted(_glob.glob(str(analysis_dir / "autoconf_*.o")))
    assert len(remaining) == AUTOCONF_LOG_HISTORY
    # oldest three removed; newest (today's rotation) kept
    for name in old_names[:3]:
        assert not (analysis_dir / name).exists()
    with open(remaining[-1], encoding="utf-8") as f:
        assert f.read() == "latest attempt\n"


def test_autoconf_launch_skips_when_claim_fails(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()

    def fail_popen(*args, **kwargs):
        raise AssertionError("worker must not launch when the claim fails")

    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", fail_popen)

    db = DummyDB()
    db.claim_result = False
    project = make_project(tmp_path)
    project.autoconf = "N"
    project.autoconf_launch(db)

    assert db.updates == []


def test_claim_tb_value_sql_is_atomic_on_real_sqlite(tmp_path):
    db = SQLiteDB(dbpath=str(tmp_path / "projects.db"))
    try:
        db.crt_tb_sql()
        db.insert_tb_sql("P001", "scrna", str(tmp_path))
        assert db.claim_tb_value_sql("P001", "pstat", "run", ["-"]) is True
        # Second concurrent worker must lose the claim.
        assert db.claim_tb_value_sql("P001", "pstat", "run", ["-"]) is False
        # 'err' autoconf stays retryable.
        db.update_tb_value_sql("P001", "autoconf", "err")
        assert db.claim_tb_value_sql("P001", "autoconf", "running", ["N", "err"]) is True
        assert db.claim_tb_value_sql("P001", "autoconf", "running", ["N", "err"]) is False
    finally:
        db.close_db()


def test_cron_lock_is_exclusive(tmp_path):
    lockpath = str(tmp_path / "cron.lock")
    with update_db.cron_lock(lockpath) as first:
        assert first is True
        with update_db.cron_lock(lockpath) as second:
            assert second is False
    # Released: a later invocation acquires it again.
    with update_db.cron_lock(lockpath) as third:
        assert third is True


def test_cron_mode1_skips_when_lock_held(monkeypatch, tmp_path):
    lockpath = str(tmp_path / "cron.lock")
    monkeypatch.setattr(update_db, "LOCK_PATH", lockpath)

    def fail_update():
        raise AssertionError("update_projects_status must not run without the lock")

    monkeypatch.setattr(update_db, "update_projects_status", fail_update)

    with update_db.cron_lock(lockpath) as acquired:
        assert acquired is True
        update_db.cron(1)  # must skip silently, not raise, not sys.exit


def test_rerun_all_resets_scan_states_and_removes_stale_sign(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    worksh = analysis / "work.sh"
    worksh.write_text("#!/bin/sh\n", encoding="utf-8")
    (analysis / "work.sh.sign").write_text("Live_long_and_prosper\n", encoding="utf-8")
    (analysis / "work.sh.o").write_text("old stdout\n", encoding="utf-8")
    (analysis / "work.sh.e").write_text("old stderr\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    for name, value in (("dirstat", "Y"), ("info", "Y"), ("data", "Y"),
                        ("autoconf", "Y"), ("pstat", "err"), ("worksh", str(worksh))):
        db.update_tb_value_sql("P001", name, value)
    db.close_db()

    update_db.rerun("P001", all=True)

    assert not (analysis / "work.sh.sign").exists()
    assert not (analysis / "work.sh.o").exists()
    assert not (analysis / "work.sh.e").exists()
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT dirstat, info, data, autoconf, pstat, run_num, pid "
                       "FROM projects WHERE proid = 'P001'")
        dirstat, info, data, autoconf, pstat, run_num, pid = db.cur.fetchone()
        assert (dirstat, info, data, autoconf) == ("N", "N", "N", "N")
        assert pstat == "-"
        assert run_num == 0
        assert pid == 0
    finally:
        db.close_db()
    # both trigger files absent -> waiting message names both
    out = capsys.readouterr().out
    assert "info/info.xlsx" in out and "Filter/GO.sign" in out
    assert "等待重新上传" in out


def test_rerun_all_warns_when_info_file_still_present(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    infodir = tmp_path / "info"
    infodir.mkdir()
    (infodir / "info.xlsx").write_bytes(b"old wrong table")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "err")
    db.close_db()

    update_db.rerun("P001", all=True)

    out = capsys.readouterr().out
    assert "仍存在" in out and "info/info.xlsx" in out
    # GO.sign absent -> also reported as waiting
    assert "Filter/GO.sign" in out and "等待重新上传" in out


def test_rerun_all_warns_when_go_sign_still_present(monkeypatch, tmp_path, capsys):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    (tmp_path / "Analysis").mkdir()
    filterdir = tmp_path / "Filter"
    filterdir.mkdir()
    (filterdir / "GO.sign").write_text("", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "err")
    db.close_db()

    update_db.rerun("P001", all=True)

    out = capsys.readouterr().out
    assert "仍存在" in out and "Filter/GO.sign" in out
    assert "info/info.xlsx" in out and "等待重新上传" in out


def test_rerun_plain_with_sign_keeps_done(monkeypatch, tmp_path):
    """Sign reconcile contract: plain rerun on a signed project is a
    reconcile, not a reset — done stays done, the sign survives."""
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    analysis = tmp_path / "Analysis"
    analysis.mkdir()
    worksh = analysis / "work.sh"
    worksh.write_text("#!/bin/sh\n", encoding="utf-8")
    (analysis / "work.sh.sign").write_text("Live_long_and_prosper\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "done")
    db.update_tb_value_sql("P001", "etime", "2026-01-01 00:00:00")
    db.update_tb_value_sql("P001", "worksh", str(worksh))
    db.close_db()

    assert update_db.rerun("P001", all=False) is True

    assert (analysis / "work.sh.sign").exists()   # never deleted
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat, etime FROM projects WHERE proid='P001'")
        pstat, etime = db.cur.fetchone()
        assert pstat == "done"
        assert etime == "2026-01-01 00:00:00"    # no-op: nothing rewritten
    finally:
        db.close_db()


def test_kill_worksh_tree_refuses_unrelated_pid():
    import os
    from annoeva._utils import kill_worksh_tree

    # Current pytest process cmdline does not contain this worksh path;
    # the helper must refuse to kill it and find no matching process.
    from annoeva._utils import NOT_RUNNING, FAILED
    assert kill_worksh_tree(os.getpid(), "/nonexistent/annoeva/work.sh") == NOT_RUNNING
    assert kill_worksh_tree(0, "") == FAILED


def test_update_tb_value_sql_handles_quotes_and_none(tmp_path):
    db = SQLiteDB(dbpath=str(tmp_path / "projects.db"))
    try:
        db.crt_tb_sql()
        db.insert_tb_sql("P001", "scrna", str(tmp_path))
        tricky = "/data/it's a dir/Analysis"
        db.update_tb_value_sql("P001", "workdir", tricky)
        db.update_tb_value_sql("P001", "conf_stde", None)
        db.cur.execute("SELECT workdir, conf_stde FROM projects WHERE proid = 'P001'")
        workdir, conf_stde = db.cur.fetchone()
        assert workdir == tricky
        assert conf_stde is None
        with pytest.raises(ValueError):
            db.update_tb_value_sql("P001", "pstat = 'x', workdir", "injected")
    finally:
        db.close_db()


def test_run_finalizes_only_own_pid(monkeypatch, tmp_path):
    import os

    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "run")
    db.update_tb_value_sql("P001", "pid", os.getpid())  # this wrapper owns the run
    db.close_db()

    update_db.run("P001", str(worksh))

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid = 'P001'")
        assert db.cur.fetchone()[0] == "err"  # exit 0 but no sign -> err
    finally:
        db.close_db()


def test_run_does_not_clobber_new_run_owned_by_other_pid(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "run")
    db.update_tb_value_sql("P001", "pid", 999999999)  # a NEW run owns the state
    db.close_db()

    update_db.run("P001", str(worksh))

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat, etime FROM projects WHERE proid = 'P001'")
        pstat, etime = db.cur.fetchone()
        assert pstat == "run"  # old wrapper must not finalize the new run
        assert etime in (None, "")
    finally:
        db.close_db()


def test_decosh_cli_is_idempotent(tmp_path):
    from click.testing import CliRunner
    from annoeva.scripts.eva import main

    worksh = tmp_path / "work.sh"
    worksh.write_text("echo analysis ok\n", encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(main, ["decosh", str(worksh)])
    assert result.exit_code == 0
    once = worksh.read_text(encoding="utf-8")
    assert "Live_long_and_prosper" in once and ".sign" in once
    result2 = runner.invoke(main, ["decosh", str(worksh)])
    assert result2.exit_code == 0
    assert worksh.read_text(encoding="utf-8") == once


def test_autoconf_sh_chain_contains_decosh(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    captured = []

    def fake_generate_shell(shell, content):
        captured.append(content)
        (analysis_dir / "autoconf.sh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: ["/usr/local/bin/annoeva"])
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)

    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    project.autoconf_run(db)

    assert f"&& /usr/local/bin/annoeva decosh {analysis_dir}/work.sh" in captured[0]


def test_manual_autoconf_sh_produces_decorated_worksh(monkeypatch, tmp_path):
    """End-to-end: real generate_shell, a fake autoconf program that writes
    a RAW work.sh, and a fake annoeva binary providing 'decosh'. run_num=1
    disables the cron-side decorate, so only the decosh line in the chain
    can wrap work.sh — proving a manual `sh autoconf.sh` suffices."""
    import sys
    import stat
    import annoeva

    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    worksh = analysis_dir / "work.sh"

    prog = tmp_path / "fake_autoconf.sh"
    prog.write_text(f"#!/bin/sh\nprintf 'echo analysis ok\\n' > {worksh}\n", encoding="utf-8")

    repo_root = Path(annoeva.__file__).resolve().parent.parent
    fake_bin = tmp_path / "annoeva"
    fake_bin.write_text(
        "#!/bin/sh\n"
        f'exec env PYTHONPATH="{repo_root}" "{sys.executable}" -c '
        '"from annoeva._utils import decorate_shell; import sys; decorate_shell(sys.argv[2])" "$@"\n',
        encoding="utf-8",
    )
    fake_bin.chmod(fake_bin.stat().st_mode | stat.S_IEXEC)

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: f"sh {prog}")
    monkeypatch.setattr("annoeva.db.project.get_annoeva_argv", lambda: [str(fake_bin)])

    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    project.run_num = 1  # cron-side decorate disabled
    project.autoconf_run(db)

    content = worksh.read_text(encoding="utf-8")
    assert "Live_long_and_prosper" in content and f"{worksh}.sign" in content
    assert (analysis_dir / "autoconf.sh.sign").exists()
    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["autoconf"] == "Y"


def test_decorate_shell_is_idempotent(tmp_path):
    from annoeva._utils import decorate_shell

    worksh = tmp_path / "work.sh"
    worksh.write_text("echo analysis ok\n", encoding="utf-8")
    decorate_shell(str(worksh))
    once = worksh.read_text(encoding="utf-8")
    decorate_shell(str(worksh))
    twice = worksh.read_text(encoding="utf-8")
    assert once == twice
    assert twice.count("==========start at") == 1


def test_run_self_heals_undecorated_worksh(monkeypatch, tmp_path):
    # Simulates: user manually ran autoconf.sh, regenerating a RAW work.sh
    # (no wrapper, no sign write). run() must decorate before executing,
    # so a successful analysis is judged 'done', not a false 'err'.
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("echo analysis ok\n", encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "run")
    import os
    db.update_tb_value_sql("P001", "pid", os.getpid())
    db.close_db()

    update_db.run("P001", str(worksh))

    assert "Live_long_and_prosper" in worksh.read_text(encoding="utf-8")
    assert (tmp_path / "work.sh.sign").exists()
    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat FROM projects WHERE proid = 'P001'")
        assert db.cur.fetchone()[0] == "done"
    finally:
        db.close_db()


def test_run_leaves_decorated_worksh_untouched(monkeypatch, tmp_path):
    from annoeva._utils import decorate_shell

    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    worksh = tmp_path / "work.sh"
    worksh.write_text("echo analysis ok\n", encoding="utf-8")
    decorate_shell(str(worksh))
    before = worksh.read_text(encoding="utf-8")

    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "run")
    import os
    db.update_tb_value_sql("P001", "pid", os.getpid())
    db.close_db()

    update_db.run("P001", str(worksh))

    assert worksh.read_text(encoding="utf-8") == before


def test_run_does_not_overwrite_state_when_not_running(monkeypatch, tmp_path):
    dbpath = str(tmp_path / "projects.db")
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)
    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "-")  # e.g. reset by a concurrent rerun
    db.close_db()

    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    update_db.run("P001", str(worksh))

    db = SQLiteDB(dbpath=dbpath)
    try:
        db.cur.execute("SELECT pstat, etime FROM projects WHERE proid = 'P001'")
        pstat, etime = db.cur.fetchone()
        assert pstat == "-"  # final status must not clobber a non-'run' state
        assert etime in (None, "")
    finally:
        db.close_db()
