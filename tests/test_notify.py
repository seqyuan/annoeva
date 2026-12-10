import json
import os

from annoeva import notify
from annoeva.db import update_db
from annoeva.db.database import SQLiteDB
from test_project import DummyDB, make_project


def _write_conf(tmp_path, body):
    conf = tmp_path / "annoeva.yaml"
    conf.write_text(body, encoding="utf-8")
    return str(conf)


# ---------------------------------------------------------------------------
# get_webhook_url: opt-in by configuration, never raises
# ---------------------------------------------------------------------------


def test_get_webhook_url_absent_file_returns_none(tmp_path):
    assert notify.get_webhook_url(str(tmp_path / "missing.yaml")) is None


def test_get_webhook_url_empty_url_returns_none(tmp_path):
    conf = _write_conf(tmp_path, "webhook:\n  url:\n")
    assert notify.get_webhook_url(conf) is None


def test_get_webhook_url_configured(tmp_path):
    conf = _write_conf(tmp_path, "webhook:\n  url: ' https://example.com/hook '\n")
    assert notify.get_webhook_url(conf) == "https://example.com/hook"


def test_get_webhook_url_malformed_config_returns_none(tmp_path):
    conf = _write_conf(tmp_path, "webhook: [broken\n")
    assert notify.get_webhook_url(conf) is None
    conf2 = _write_conf(tmp_path, "webhook: just-a-string\n")
    assert notify.get_webhook_url(conf2) is None


# ---------------------------------------------------------------------------
# payload adaptation
# ---------------------------------------------------------------------------


def test_build_payload_platform_detection():
    text = "hello"
    wecom = notify._build_payload("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x", text)
    assert wecom == {"msgtype": "text", "text": {"content": text}}
    ding = notify._build_payload("https://oapi.dingtalk.com/robot/send?access_token=x", text)
    assert ding == {"msgtype": "text", "text": {"content": text}}
    feishu = notify._build_payload("https://open.feishu.cn/open-apis/bot/v2/hook/x", text)
    assert feishu == {"msg_type": "text", "content": {"text": text}}
    generic = notify._build_payload("https://hooks.slack.com/services/x", text)
    assert generic == {"text": text}


# ---------------------------------------------------------------------------
# notify_error: skip / send / failure isolation
# ---------------------------------------------------------------------------


def test_notify_error_skips_without_url(monkeypatch, tmp_path):
    def fail_urlopen(*args, **kwargs):
        raise AssertionError("must not send when no webhook url configured")

    monkeypatch.setattr(notify.urllib.request, "urlopen", fail_urlopen)
    assert notify.notify_error("P001", "scrna", str(tmp_path), "work", "/no/such/log") is False


class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_notify_error_sends_with_log_tail(monkeypatch, tmp_path):
    conf = _write_conf(tmp_path, "webhook:\n  url: https://qyapi.weixin.qq.com/hook\n")
    monkeypatch.setattr(notify, "CONF_PATH", conf)
    log = tmp_path / "work.sh.e"
    log.write_text("\n".join(f"line{i}" for i in range(20)) + "\n", encoding="utf-8")

    sent = []

    def fake_urlopen(req, timeout=None):
        sent.append((req, timeout))
        return _FakeResponse()

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    assert notify.notify_error("P001", "scrna", str(tmp_path), "work", str(log)) is True

    req, timeout = sent[0]
    assert timeout == notify.WEBHOOK_TIMEOUT_SECONDS
    payload = json.loads(req.data.decode("utf-8"))
    content = payload["text"]["content"]
    assert "P001" in content and "work" in content
    assert "line19" in content and "line15" in content  # last 5 lines
    assert "line14" not in content


def test_notify_error_swallows_send_failure(monkeypatch, tmp_path):
    conf = _write_conf(tmp_path, "webhook:\n  url: https://example.com/hook\n")
    monkeypatch.setattr(notify, "CONF_PATH", conf)

    def broken_urlopen(*args, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(notify.urllib.request, "urlopen", broken_urlopen)
    assert notify.notify_error("P001", "scrna", str(tmp_path), "autoconf", "/no/log") is False


# ---------------------------------------------------------------------------
# transition-only notification at the three hook points
# ---------------------------------------------------------------------------


def _failing_autoconf(monkeypatch, tmp_path):
    analysis_dir = tmp_path / "Analysis"
    analysis_dir.mkdir(exist_ok=True)
    autoconf_sh = analysis_dir / "autoconf.sh"

    def fake_generate_shell(shell, content):
        autoconf_sh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")

    monkeypatch.setattr("annoeva.db.project.get_config_autoconf", lambda ptype: "/bin/true")
    monkeypatch.setattr("annoeva.db.project.generate_shell", fake_generate_shell)


def test_autoconf_notifies_first_err_but_not_retries(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        "annoeva.db.project.notify_error",
        lambda *args: calls.append(args) or True,
    )
    _failing_autoconf(monkeypatch, tmp_path)

    # First failure: running -> err, notify once.
    db = DummyDB()
    db.state["autoconf"] = "running"
    project = make_project(tmp_path)
    project.autoconf = "running"
    project.autoconf_run(db, retry=False)
    assert len(calls) == 1
    assert calls[0][3] == "autoconf"

    # Retry of an already-err autoconf (--retry): silent.
    db2 = DummyDB()
    db2.state["autoconf"] = "running"
    project2 = make_project(tmp_path)
    project2.autoconf = "running"
    project2.autoconf_run(db2, retry=True)
    assert len(calls) == 1


def test_check_work_stat_notifies_on_run_to_err(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        "annoeva.db.project.notify_error",
        lambda *args: calls.append(args) or True,
    )
    (tmp_path / "Analysis").mkdir()
    project = make_project(tmp_path)
    project.pstat = "run"
    project.pid = 987654
    db = DummyDB()
    db.state["pstat"] = "run"  # F2: the guarded UPDATE requires a 'run' row
    monkeypatch.setattr("annoeva.db.project.WORK_STAT_FINALIZE_GRACE_SECONDS", 0)
    monkeypatch.setattr(project, "_process_matches_worksh", lambda pid, worksh: False)
    monkeypatch.setattr(project, "_find_running_worksh_pid", lambda worksh: 0)

    project.check_work_stat(db)

    assert len(calls) == 1
    assert calls[0][3] == "work"


def _setup_run_db(tmp_path, pid):
    dbpath = str(tmp_path / "projects.db")
    worksh = tmp_path / "work.sh"
    worksh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")  # no sign -> err
    db = SQLiteDB(dbpath=dbpath)
    db.crt_tb_sql()
    db.insert_tb_sql("P001", "scrna", str(tmp_path))
    db.update_tb_value_sql("P001", "pstat", "run")
    db.update_tb_value_sql("P001", "pid", pid)
    db.close_db()
    return dbpath, str(worksh)


def test_run_notifies_when_it_finalizes_err(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        "annoeva.db.update_db.notify_error",
        lambda *args: calls.append(args) or True,
    )
    dbpath, worksh = _setup_run_db(tmp_path, os.getpid())
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)

    update_db.run("P001", worksh)

    assert len(calls) == 1
    assert calls[0][0] == "P001" and calls[0][3] == "work"


def test_run_does_not_notify_when_transition_not_owned(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        "annoeva.db.update_db.notify_error",
        lambda *args: calls.append(args) or True,
    )
    dbpath, worksh = _setup_run_db(tmp_path, 999999999)  # another run owns it
    monkeypatch.setattr(update_db, "DB_PATH", dbpath)

    update_db.run("P001", worksh)

    assert calls == []
