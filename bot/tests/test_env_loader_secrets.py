import pytest

from env_loader import required_secret


def test_required_secret_rejects_missing_and_placeholder_values(monkeypatch):
    monkeypatch.setenv("_HOJA_ENV_LOADED", "1")
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD"):
        required_secret("POSTGRES_PASSWORD")

    monkeypatch.setenv("POSTGRES_PASSWORD", "REPLACE_WITH_STRONG_POSTGRES_PASSWORD")
    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD"):
        required_secret("POSTGRES_PASSWORD")

    monkeypatch.setenv("POSTGRES_PASSWORD", "configured-in-environment")
    assert required_secret("POSTGRES_PASSWORD") == "configured-in-environment"
