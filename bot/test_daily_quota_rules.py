import sys
from unittest.mock import Mock

import pytest

sys.path.append("src")

import linet


@pytest.fixture(autouse=True)
def established_user_quota_policy(monkeypatch):
    """These tests exercise level thresholds after the new-user grace period."""
    monkeypatch.setattr(linet, "_get_db_connection", Mock())
    monkeypatch.setattr(linet, "is_new_user_unlimited", lambda *_: False)


def test_level_5_is_not_daily_quota_limited():
    original_get_config = linet._get_global_config_int
    original_huggin_manager = linet.HugginManager

    class StubHuggin:
        def get_hoja_level(self, line_user_id):
            return 5

    try:
        linet._get_global_config_int = lambda key, default: 5 if key == "daily_quota_max_level" else default
        linet.HugginManager = StubHuggin
        assert linet._is_daily_quota_limited_user("U00000000000000000000000000000001") is False
    finally:
        linet._get_global_config_int = original_get_config
        linet.HugginManager = original_huggin_manager


def test_level_4_is_daily_quota_limited():
    original_get_config = linet._get_global_config_int
    original_huggin_manager = linet.HugginManager

    class StubHuggin:
        def get_hoja_level(self, line_user_id):
            return 4

    try:
        linet._get_global_config_int = lambda key, default: 5 if key == "daily_quota_max_level" else default
        linet.HugginManager = StubHuggin
        assert linet._is_daily_quota_limited_user("U00000000000000000000000000000001") is True
    finally:
        linet._get_global_config_int = original_get_config
        linet.HugginManager = original_huggin_manager
