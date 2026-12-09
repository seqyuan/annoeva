from types import SimpleNamespace

import pytest

from annoeva.db.project import Project
from annoeva.db.database import SQLiteDB
from annoeva.db import update_db


class DummyDB:
    def __init__(self):
        self.updates = []
        self.conn = SimpleNamespace(commit=lambda: None)
        self.cur = SimpleNamespace(execute=lambda *args, **kwargs: None, fetchone=self.fetchone)
        self.current_pstat = "run"
        self.state = {"pstat": "-", "autoconf": "N"}
        self.claim_result = None  # None = simulate real atomic claim

    def update_tb_value_sql(self, proid, name, value):
        self.updates.append((proid, name, value))
        self.state[name] = value
        if name == "pstat":
            self.current_pstat = value

    def claim_tb_value_sql(self, proid, name, new_value, expected_values):
        if self.claim_result is not None:
            return self.claim_result
        if self.state.get(name) not in expected_values:
            return False
        self.update_tb_value_sql(proid, name, new_value)
        return True

    def fetchone(self):
        return (self.current_pstat,)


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

    monkeypatch.setattr("annoeva.db.project.get_annoeva_path", lambda: "/usr/local/bin/annoeva")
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
            "echo Live_long_and_prosper 1>&2\n",
            encoding="utf-8",
        )

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)

    db = DummyDB()
    project = make_project(tmp_path)
    project.autoconf = "N"
    project.run_num = 1

    project.autoconf_exe(db)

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
    project = make_project(tmp_path)
    project.autoconf = "N"

    project.autoconf_exe(db)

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

    monkeypatch.setattr("annoeva.db.project.get_annoeva_path", lambda: "/usr/local/bin/annoeva")
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", fail_popen)

    db = DummyDB()
    db.claim_result = False  # another cron pass already claimed '-' -> 'run'
    make_project(tmp_path).at_sh_v2(db)

    assert db.updates == []


def test_at_sh_v2_releases_claim_when_popen_fails(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()
    (analysis_dir / "work.sh").write_text("#!/bin/sh\n", encoding="utf-8")

    def broken_popen(*args, **kwargs):
        raise OSError("spawn failed")

    monkeypatch.setattr("annoeva.db.project.get_annoeva_path", lambda: "/usr/local/bin/annoeva")
    monkeypatch.setattr("annoeva.db.project.subprocess.Popen", broken_popen)

    db = DummyDB()
    with pytest.raises(OSError):
        make_project(tmp_path).at_sh_v2(db)

    updates = dict((name, value) for _, name, value in db.updates)
    assert updates["pstat"] == "-"  # claim released for the next cron pass


def test_autoconf_exe_skips_when_claim_fails(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir()

    def fail_generate_shell(*args, **kwargs):
        raise AssertionError("autoconf.sh must not run when the claim fails")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fail_generate_shell)

    db = DummyDB()
    db.claim_result = False
    project = make_project(tmp_path)
    project.autoconf = "N"
    project.autoconf_exe(db)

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
