# -*- coding: utf-8 -*-
"""Version single-consistency guard (v2.2.0 review E1, landed in the
v2.2.3 review fix batch).

The version lives in TWO hand-maintained places: pyproject.toml and
annoeva/__init__.py. A mismatch only surfaces at release time, when it
is most expensive. This test makes it surface at test time instead.
Installed-metadata equality is deliberately NOT asserted: an editable
install's metadata is frozen at install time and would false-alarm
between a version bump and the next reinstall.
"""
import re
from pathlib import Path

import annoeva

ROOT = Path(__file__).resolve().parents[1]


def test_version_sources_match():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version = "([^"]+)"', text, re.M)
    assert m, "pyproject.toml has no version line"
    assert annoeva.__version__ == m.group(1), (
        f"version drift: __init__.py={annoeva.__version__} "
        f"pyproject.toml={m.group(1)} — bump both together"
    )
