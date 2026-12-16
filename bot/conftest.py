"""Suite-wide safety net for AGICTO.

AGICTO is now the first provider attempted for every LLM call, so a developer
machine with a real key in .env would otherwise make billable network requests
during tests and mask the provider the test is actually exercising. Force it to
"unconfigured" everywhere; tests that exercise AGICTO opt back in by setting the
environment themselves (see tests/test_agicto_routing.py).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "src"))


@pytest.fixture(autouse=True)
def _disable_agicto_by_default(monkeypatch):
    try:
        import agicto_provider
    except ImportError:  # pragma: no cover - suites that never import src/
        return
    monkeypatch.setenv("AGICTO_API_KEY", "")
    monkeypatch.setenv("AGICTO_CHAT_MODEL", "")
    monkeypatch.setattr(agicto_provider, "_read_global_config", lambda: {})
    agicto_provider.invalidate_config_cache()
    yield
    agicto_provider.invalidate_config_cache()
