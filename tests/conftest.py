import pytest


@pytest.fixture(autouse=True)
def _disable_webhook(monkeypatch, tmp_path):
    """Point the webhook config at an absent file for every test, so the
    suite can never send real network notifications. Tests that exercise
    notifications override CONF_PATH / urlopen explicitly."""
    monkeypatch.setattr(
        "annoeva.notify.CONF_PATH", str(tmp_path / "absent_annoeva.yaml")
    )
    monkeypatch.setattr(
        "annoeva.notify.NOTIFY_DEDUP_PATH", str(tmp_path / "notify_dedup.json")
    )


@pytest.fixture(autouse=True)
def _isolate_side_paths(monkeypatch, tmp_path):
    """Keep heartbeat/alert files and the autoconf timeout config out of
    the real ~/.annoeva during tests."""
    monkeypatch.setattr(
        "annoeva.db.update_db.HEARTBEAT_PATH", str(tmp_path / "last_scan.json")
    )
    monkeypatch.setattr(
        "annoeva.db.update_db.ALERT_STATE_PATH", str(tmp_path / "last_alert.json")
    )
    monkeypatch.setattr(
        "annoeva.db.project.get_autoconf_timeout", lambda default=600: default
    )
    monkeypatch.setattr(
        "annoeva.db.update_db.LOCKS_DIR", str(tmp_path / "locks")
    )
    monkeypatch.setattr(
        "annoeva.db.update_db.ARCHIVE_DIR", str(tmp_path / "archive")
    )
    monkeypatch.setattr(
        "annoeva.db.update_db.CONF_PATH", str(tmp_path / "absent_conf.yaml")
    )
