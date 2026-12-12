"""Slim container images have no system time-zone database: the `tzdata` package must ship with the app.
(Staging's first call failed on ZoneInfo('Asia/Calcutta') without it.)"""

from __future__ import annotations

import importlib.util
from zoneinfo import ZoneInfo


def test_tzdata_package_is_installed():
    assert importlib.util.find_spec("tzdata") is not None


def test_common_and_legacy_zone_names_load():
    for name in ("America/Chicago", "America/New_York", "Asia/Calcutta", "Asia/Kolkata", "UTC"):
        assert ZoneInfo(name).key == name
