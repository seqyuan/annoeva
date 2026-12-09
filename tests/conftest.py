import pytest


@pytest.fixture(autouse=True)
def _disable_webhook(monkeypatch, tmp_path):
    """Point the webhook config at an absent file for every test, so the
    suite can never send real network notifications. Tests that exercise
    notifications override CONF_PATH / urlopen explicitly."""
    monkeypatch.setattr(
        "annoeva.notify.CONF_PATH", str(tmp_path / "absent_annoeva.yaml")
    )
