from types import SimpleNamespace

from annoeva.db.project import Project


class DummyDB:
    def __init__(self):
        self.updates = []
        self.conn = SimpleNamespace(commit=lambda: None)
        self.cur = SimpleNamespace(execute=lambda *args, **kwargs: None, fetchone=self.fetchone)
        self.current_pstat = "run"

    def update_tb_value_sql(self, proid, name, value):
        self.updates.append((proid, name, value))
        if name == "pstat":
            self.current_pstat = value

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
