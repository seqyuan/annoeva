# -*- coding: utf-8 -*-
"""2.2.1: config-path UX + atomic pautoconf write.

Risk chain being cut: `annoeva conf` used to print ONLY the packaged
evaconf.yaml path -> users edited site-packages -> the next pip upgrade
wiped their edits. Now the effective user-level CONF_PATH is printed
first, and the packaged path is labeled read-only/replace-on-upgrade.

Also: add_config_autoconf wrote CONF_PATH via direct open('w') — a crash
mid-dump could truncate the user's config. Now tmp + os.replace.
"""
import os

import yaml
import pytest
from click.testing import CliRunner

from annoeva.config import conf as conf_mod
from annoeva.scripts import eva


def test_conf_cli_prints_effective_user_path(monkeypatch, tmp_path):
    user_conf = str(tmp_path / "annoeva.yaml")
    monkeypatch.setattr(eva, "CONF_PATH", user_conf)
    monkeypatch.setattr(eva, "personal_config", lambda: None)
    monkeypatch.setattr(eva, "get_annoeva_cron_cmd", lambda: "/usr/bin/annoeva")

    class FakeCronlist:
        def __init__(self, confpath, program):
            assert confpath.endswith("annoeva.yaml")

        def add_cron(self):
            pass

    monkeypatch.setattr(eva, "cronlist", FakeCronlist)
    result = CliRunner().invoke(eva.main, ["conf"])
    assert result.exit_code == 0
    assert user_conf in result.output
    assert "升级不会覆盖" in result.output
    assert "只读" in result.output and "请勿编辑" in result.output
    # effective path must come FIRST (it is the one users should act on)
    assert result.output.index(user_conf) < result.output.index("evaconf.yaml")


def test_pautoconf_atomic_write_preserves_original_on_dump_failure(
        monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    confpath = home / "annoeva.yaml"
    original = "cronnode: node01\nwebhook:\n  url: https://example/hook\n"
    confpath.write_text(original, encoding="utf-8")
    monkeypatch.setattr(conf_mod, "DB_DIR", str(home))
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(confpath))

    def boom(*a, **k):
        raise RuntimeError("crash mid-dump")

    monkeypatch.setattr(conf_mod.yaml, "safe_dump", boom)
    with pytest.raises(RuntimeError):
        conf_mod.add_config_autoconf("/path/autoconf", "scrna")
    # the user's config must be byte-for-byte intact
    assert confpath.read_text(encoding="utf-8") == original


def test_pautoconf_normal_write_keeps_keys_and_leaves_no_tmp(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    confpath = home / "annoeva.yaml"
    confpath.write_text(
        "cronnode: node01\nwebhook:\n  url: https://example/hook\n",
        encoding="utf-8")
    monkeypatch.setattr(conf_mod, "DB_DIR", str(home))
    monkeypatch.setattr(conf_mod, "CONF_PATH", str(confpath))

    conf_mod.add_config_autoconf("/path/autoconf", "scrna")
    data = yaml.safe_load(confpath.read_text(encoding="utf-8"))
    assert data["cronnode"] == "node01"
    assert data["webhook"]["url"] == "https://example/hook"
    assert data["autoconf"]["scrna"] == "/path/autoconf"
    assert not os.path.exists(str(confpath) + ".tmp")