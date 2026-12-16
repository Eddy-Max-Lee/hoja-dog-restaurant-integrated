"""AGICTO-first routing.

Spec: docs/superpowers/specs/2026-08-27-agicto-first-llm-routing-design.md
All providers are faked; no billable network request is made.
"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import agicto_provider
from myHuggin import HugginManager


@pytest.fixture(autouse=True)
def _agicto_env(monkeypatch):
    monkeypatch.setenv("_HOJA_ENV_LOADED", "1")  # do not read the real .env
    monkeypatch.setenv("AGICTO_API_KEY", "test-agicto-key")
    monkeypatch.setenv("AGICTO_CHAT_MODEL", "test-agicto-model")
    monkeypatch.setenv("AGICTO_BASE_URL", "https://api.agicto.cn/v1")
    monkeypatch.setenv("AGICTO_TIMEOUT_SECONDS", "7")
    # never touch the real hoja_global_config table from tests
    monkeypatch.setattr(agicto_provider, "_read_global_config", lambda: {})
    agicto_provider.invalidate_config_cache()
    yield
    agicto_provider.invalidate_config_cache()


# --- admin console config (hoja_global_config) ------------------------------

def test_global_config_wins_over_environment(monkeypatch):
    monkeypatch.setattr(
        agicto_provider,
        "_read_global_config",
        lambda: {"agicto_api_key": "db-key", "agicto_chat_model": "db-model", "agicto_base_url": "https://db.example/v1"},
    )
    agicto_provider.invalidate_config_cache()

    assert agicto_provider.api_key() == "db-key"
    assert agicto_provider.chat_model() == "db-model"
    assert agicto_provider.base_url() == "https://db.example/v1"


def test_blank_or_placeholder_global_config_falls_back_to_env(monkeypatch):
    monkeypatch.setattr(
        agicto_provider,
        "_read_global_config",
        lambda: {"agicto_api_key": "", "agicto_chat_model": "REPLACE_WITH_AGICTO_CHAT_MODEL"},
    )
    agicto_provider.invalidate_config_cache()

    assert agicto_provider.api_key() == "test-agicto-key"
    assert agicto_provider.chat_model() == "test-agicto-model"
    assert agicto_provider.base_url() == "https://api.agicto.cn/v1"


def test_unreachable_database_keeps_env_config(monkeypatch, capsys):
    def _boom():
        raise RuntimeError("could not connect to server")

    monkeypatch.setattr(agicto_provider, "_read_global_config", _boom)
    agicto_provider.invalidate_config_cache()

    assert agicto_provider.is_configured() is True
    assert "status=skipped" in capsys.readouterr().out


def test_global_config_is_cached(monkeypatch):
    calls = []

    def _counted():
        calls.append(1)
        return {"agicto_api_key": "db-key", "agicto_chat_model": "db-model"}

    monkeypatch.setattr(agicto_provider, "_read_global_config", _counted)
    agicto_provider.invalidate_config_cache()

    for _ in range(5):
        agicto_provider.is_configured()

    assert len(calls) == 1


class _FakeCompletions:
    def __init__(self, content=None, error=None):
        self.content = content
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))],
            usage=None,
        )


class _FakeClient:
    def __init__(self, content=None, error=None):
        self.completions = _FakeCompletions(content=content, error=error)
        self.chat = SimpleNamespace(completions=self.completions)
        self.timeout = None

    def with_options(self, timeout):
        self.timeout = timeout
        return self


def _fake_agicto(monkeypatch, content=None, error=None):
    client = _FakeClient(content=content, error=error)
    monkeypatch.setattr(agicto_provider, "_build_client", lambda timeout: client)
    return client


def _manager():
    manager = HugginManager.__new__(HugginManager)
    manager.model = "hf-model"
    manager.api_key = "hf-token"
    manager.backup_api_key = ""
    manager.openai_api_key = ""
    manager.gemini_api_key = ""
    manager.gemini_cli_enabled = False
    manager.ai_request_timeout = 7.0
    manager.high_tier_guide = ""
    manager._log_usage = lambda *args, **kwargs: None
    manager._log_cli_usage = lambda *args, **kwargs: None
    return manager


def _blow_up_fallback(monkeypatch, manager):
    """Any pre-existing provider call fails the test loudly."""

    def _boom(*args, **kwargs):
        raise AssertionError("fallback provider must not be called after AGICTO succeeds")

    monkeypatch.setattr(manager, "_build_client_and_model", _boom)
    monkeypatch.setattr(manager, "_build_client_and_model_with_key", _boom)
    monkeypatch.setattr(manager, "_gemini_cli_is_available", lambda: False)


# --- configuration contract -------------------------------------------------

def test_is_configured_requires_key_and_model(monkeypatch):
    assert agicto_provider.is_configured() is True
    monkeypatch.setenv("AGICTO_CHAT_MODEL", "REPLACE_WITH_AGICTO_CHAT_MODEL")
    assert agicto_provider.is_configured() is False
    monkeypatch.setenv("AGICTO_CHAT_MODEL", "test-agicto-model")
    monkeypatch.setenv("AGICTO_API_KEY", "")
    assert agicto_provider.is_configured() is False


def test_unconfigured_agicto_is_skipped_without_client(monkeypatch):
    monkeypatch.setenv("AGICTO_API_KEY", "REPLACE_WITH_AGICTO_API_KEY")

    def _boom(timeout):
        raise AssertionError("must not build an AGICTO client when unconfigured")

    monkeypatch.setattr(agicto_provider, "_build_client", _boom)
    assert agicto_provider.try_chat_completion(messages=[], endpoint="test") is None


def test_timeout_is_bounded(monkeypatch):
    monkeypatch.setenv("AGICTO_TIMEOUT_SECONDS", "900")
    assert agicto_provider.timeout_seconds() == agicto_provider.MAX_TIMEOUT_SECONDS
    monkeypatch.setenv("AGICTO_TIMEOUT_SECONDS", "not-a-number")
    assert agicto_provider.timeout_seconds() == agicto_provider.DEFAULT_TIMEOUT_SECONDS


# --- request shape ----------------------------------------------------------

def test_agicto_receives_model_messages_json_format_and_limits(monkeypatch):
    client = _fake_agicto(monkeypatch, content='{"is_food_related": true}')
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    manager.classify_food_content("好吃的牛肉麵", platform_name="IG", line_user_id="U1")

    assert len(client.completions.calls) == 1
    call = client.completions.calls[0]
    assert call["model"] == "test-agicto-model"
    assert call["messages"][0]["role"] == "system"
    assert call["response_format"] == {"type": "json_object"}
    assert call["temperature"] == 0.1
    assert call["max_tokens"] == 220
    # Thinking models spend max_tokens on reasoning and truncate the JSON unless effort is capped.
    assert call["reasoning_effort"] == "low"


def test_reasoning_effort_is_configurable_and_can_be_disabled(monkeypatch):
    monkeypatch.setenv("AGICTO_REASONING_EFFORT", "minimal")
    assert agicto_provider.reasoning_effort() == "minimal"

    assert "agicto_reasoning_effort" in agicto_provider.CONFIG_KEYS

    monkeypatch.setenv("AGICTO_REASONING_EFFORT", "off")
    client = _fake_agicto(monkeypatch, content='{"ok": true}')
    agicto_provider.chat_completion(messages=[{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in client.completions.calls[0]


def test_usage_is_recorded_as_agicto_provider(monkeypatch):
    _fake_agicto(monkeypatch, content='{"is_food_related": true}')
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)
    recorded = {}
    manager._log_usage = lambda *args, **kwargs: recorded.update(kwargs)

    manager.classify_food_content("好吃的牛肉麵")

    assert recorded["provider"] == "agicto"
    assert recorded["model"] == "test-agicto-model"


# --- AGICTO first, no fallback on success -----------------------------------

def test_food_relevance_uses_agicto_first(monkeypatch):
    _fake_agicto(monkeypatch, content='{"is_food_related": false, "reason": "不是美食", "confidence": 0.9}')
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    result = manager.classify_food_content("這是一篇汽車評測")

    assert result["is_food_related"] is False


def test_summary_uses_agicto_first(monkeypatch):
    payload = {
        "店家名稱": "測試餐廳",
        "店家地址": "台北市測試路1號",
        "評語": "好吃",
        "推薦餐點": "牛肉麵",
        "預約方式": "02-12345678",
    }
    _fake_agicto(monkeypatch, content=json.dumps(payload, ensure_ascii=False))
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    summary, data = manager.getHugginReply("貼文內容", skip_relevance_gate=True)

    assert data == payload
    assert "測試餐廳" in summary


def test_candidate_extract_uses_agicto_first(monkeypatch):
    _fake_agicto(
        monkeypatch,
        content=json.dumps({"restaurants": [{"name": "A店"}, {"name": "B店"}]}, ensure_ascii=False),
    )
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    rows = manager.extract_restaurant_candidates("兩家店的貼文")

    assert [row["name"] for row in rows] == ["A店", "B店"]


def test_command_intent_uses_agicto_first(monkeypatch):
    _fake_agicto(monkeypatch, content='{"action": "show_help_flex", "confidence": 0.8}')
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    result = manager.classify_command_intent("怎麼用", ["show_help_flex", "mute_hoja"])

    assert result == {"action": "show_help_flex", "confidence": 0.8}


def test_restaurant_labels_use_agicto_first(monkeypatch):
    _fake_agicto(monkeypatch, content='{"labels": ["😋 好吃", "💰 平價"]}')
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    labels = manager.generate_restaurant_labels({"評語": "好吃又便宜"})

    assert labels == ["😋 好吃", "💰 平價"]


def test_food_dialogue_uses_agicto_first(monkeypatch):
    _fake_agicto(
        monkeypatch,
        content=json.dumps(
            {"intent": "recommendation", "is_food_related": True, "restaurants": [], "reply": "汪"},
            ensure_ascii=False,
        ),
    )
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    result = manager.analyze_food_dialogue("台中有什麼好吃的")

    assert result["intent"] == "recommendation"
    assert result["is_food_related"] is True


def test_arbitration_uses_agicto_first(monkeypatch):
    _fake_agicto(
        monkeypatch,
        content=json.dumps(
            {"decision": "candidate", "candidate_id": "C1", "confidence": 0.9, "reason_codes": ["name"], "reason": "符合"},
            ensure_ascii=False,
        ),
    )
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    result = manager.arbitrate_google_candidates(
        {"instagram": {}, "candidates": [{"candidate_id": "C1", "name": "候選一"}]}
    )

    assert result["decision"] == "candidate"
    assert result["candidate_id"] == "C1"


def test_arbitration_none_is_a_business_answer(monkeypatch):
    _fake_agicto(
        monkeypatch,
        content=json.dumps({"decision": "none", "candidate_id": None, "confidence": 0.7, "reason_codes": [], "reason": "都不是"}),
    )
    manager = _manager()
    _blow_up_fallback(monkeypatch, manager)

    result = manager.arbitrate_google_candidates(
        {"instagram": {}, "candidates": [{"candidate_id": "C1", "name": "候選一"}]}
    )

    assert result["decision"] == "none"


# --- fallback after AGICTO failure ------------------------------------------

@pytest.mark.parametrize(
    "content,error",
    [
        (None, RuntimeError("transport failure")),
        (None, PermissionError("401 authentication failed")),
        (None, TimeoutError("timed out")),
        ("", None),
        ("not json at all", None),
    ],
)
def test_existing_provider_runs_after_agicto_failure(monkeypatch, content, error):
    _fake_agicto(monkeypatch, content=content, error=error)
    manager = _manager()
    monkeypatch.setattr(manager, "_gemini_cli_is_available", lambda: False)
    hf_client = _FakeClient(content='{"is_food_related": true, "reason": "hf", "confidence": 0.5}')
    monkeypatch.setattr(
        manager,
        "_build_client_and_model",
        lambda requested_model=None: (hf_client, "hf-model"),
    )

    result = manager.classify_food_content("貼文")

    assert result["is_food_related"] is True
    assert result["reason"] == "hf"
    assert len(hf_client.completions.calls) == 1


def test_unconfigured_agicto_falls_through_to_existing_chain(monkeypatch):
    monkeypatch.setenv("AGICTO_API_KEY", "")
    monkeypatch.setattr(
        agicto_provider,
        "_build_client",
        lambda timeout: (_ for _ in ()).throw(AssertionError("AGICTO must be skipped")),
    )
    manager = _manager()
    monkeypatch.setattr(manager, "_gemini_cli_is_available", lambda: False)
    hf_client = _FakeClient(content='{"is_food_related": true, "reason": "hf", "confidence": 0.5}')
    monkeypatch.setattr(
        manager,
        "_build_client_and_model",
        lambda requested_model=None: (hf_client, "hf-model"),
    )

    assert manager.classify_food_content("貼文")["reason"] == "hf"


def test_failure_log_hides_secrets(monkeypatch, capsys):
    _fake_agicto(monkeypatch, error=RuntimeError("boom"))
    assert agicto_provider.try_chat_completion(messages=[], endpoint="food_relevance") is None
    out = capsys.readouterr().out
    assert "test-agicto-key" not in out
    assert "provider=agicto" in out
    assert "endpoint=food_relevance" in out


# --- async Qwen gateway -----------------------------------------------------

def test_qwen_gateway_prefers_agicto(monkeypatch):
    from qwen_agent.app.core.config import Settings
    from qwen_agent.app.models.schemas import ChatMessage
    from qwen_agent.app.providers import real_provider

    settings = Settings(
        app_name="test",
        provider_mode="real",
        db_path=":memory:",
        qwen_api_key=None,
        qwen_model_url=None,
        bailian_api_key=None,
        bailian_agent_url=None,
        request_timeout=5.0,
    )
    seen = {}

    async def _fake_body(**kwargs):
        seen.update(kwargs)
        return {"choices": [{"message": {"content": "agicto reply"}}], "usage": {"total_tokens": 3}}

    monkeypatch.setattr(real_provider.agicto_provider, "is_configured", lambda: True)
    monkeypatch.setattr(real_provider.agicto_provider, "achat_completion_body", _fake_body)

    provider = real_provider.RealProvider(settings)
    response = asyncio.run(
        provider.chat_model(
            model="qwen-max",
            messages=[ChatMessage(role="user", content="hi")],
            session_id="s1",
            temperature=0.2,
            max_tokens=100,
        )
    )

    # Upstream Qwen is unconfigured, so reaching it would have raised AppError.
    assert response.reply_text == "agicto reply"
    assert seen["messages"][-1]["content"] == "hi"

    agent_response = asyncio.run(
        provider.chat_agent(
            app_id="app",
            prompt="hello",
            session_id="s1",
            user_id=None,
            debug=False,
            history=[ChatMessage(role="user", content="earlier")],
        )
    )
    assert agent_response.reply_text == "agicto reply"
    assert [m["content"] for m in seen["messages"]] == ["earlier", "hello"]
