import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from myHuggin import HugginManager
import myHuggin


class _FakeCompletions:
    def __init__(self):
        self.models = []

    def create(self, **kwargs):
        model = kwargs["model"]
        self.models.append(model)
        if model == "Qwen/Qwen2.5-7B-Instruct":
            raise RuntimeError("model_not_supported: not supported by any provider")
        if model == "Qwen/Qwen2.5-72B-Instruct":
            return SimpleNamespace(choices=[])
        raise AssertionError(f"unexpected fallback model: {model}")


def test_model_fallback_moves_from_retired_qwen_to_live_model(monkeypatch):
    manager = HugginManager.__new__(HugginManager)
    manager.model = "Qwen/Qwen2.5-7B-Instruct"
    completions = _FakeCompletions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setenv("HF_MODEL", "Qwen/Qwen2.5-7B-Instruct")

    result = manager._create_completion_with_model_fallback(
        client,
        model=manager.model,
        messages=[{"role": "user", "content": "test"}],
    )

    assert result.choices == []
    assert completions.models == [
        "Qwen/Qwen2.5-7B-Instruct",
        "Qwen/Qwen2.5-72B-Instruct",
    ]
    assert manager.model == "Qwen/Qwen2.5-72B-Instruct"


def test_food_classifier_fails_open_when_provider_is_unavailable(monkeypatch):
    manager = HugginManager.__new__(HugginManager)
    manager.model = "Qwen/Qwen2.5-72B-Instruct"
    manager.api_key = "hf-test"
    manager.backup_api_key = ""
    manager.openai_api_key = ""
    monkeypatch.setattr(manager, "_gemini_cli_is_available", lambda: False)
    monkeypatch.setattr(
        manager,
        "_build_client_and_model",
        lambda _model: (_ for _ in ()).throw(RuntimeError("provider unavailable")),
    )

    result = manager.classify_food_content(
        "帝王蟹、A5 和牛和火鍋吃到飽",
        platform_name="Instagram",
    )

    assert result == {
        "is_food_related": True,
        "reason": "分類服務暫時不可用，繼續解析",
        "confidence": 0.0,
        "classification_error": True,
    }


def test_openai_compatible_client_has_short_timeout_and_no_sdk_retries(monkeypatch):
    captured = {}

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return object()

    manager = HugginManager.__new__(HugginManager)
    manager.model = "Qwen/Qwen2.5-72B-Instruct"
    manager.api_key = "hf-test"
    manager.openai_api_key = ""
    manager.base_url = "https://router.huggingface.co/v1"
    manager.ai_request_timeout = 7.0
    monkeypatch.setattr(myHuggin, "OpenAI", fake_openai)

    client, model = manager._build_client_and_model(manager.model)

    assert client is not None
    assert model == manager.model
    assert captured == {
        "base_url": "https://router.huggingface.co/v1",
        "api_key": "hf-test",
        "timeout": 7.0,
        "max_retries": 0,
    }


def test_restaurant_label_generation_uses_restrained_priority_prompt(monkeypatch):
    captured = {}
    manager = HugginManager.__new__(HugginManager)
    manager.model = "Qwen/Qwen2.5-72B-Instruct"
    manager.api_key = "hf-test"
    manager.backup_api_key = ""
    manager.openai_api_key = ""
    manager.gemini_api_key = ""

    def fake_completion(_client, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"labels":["😋 好吃","💰 平價"]}'))],
            usage=None,
        )

    monkeypatch.setattr(manager, "_build_client_and_model", lambda _model: (object(), manager.model))
    monkeypatch.setattr(manager, "_create_completion_with_model_fallback", fake_completion)
    monkeypatch.setattr(manager, "_log_usage", lambda *args, **kwargs: None)

    labels = manager.generate_restaurant_labels(
        {
            "評語": "排骨外酥內嫩，套餐價格平實。",
            "推薦餐點": "排骨飯、滷肉飯",
            "Google星等": "4.9",
            "google_rating_count": 377,
            "google_gemini_summary": "顧客喜歡排骨與古早味餐點。",
        },
        line_user_id="line-user",
    )

    prompt = captured["messages"][1]["content"]
    assert labels == ["😋 好吃", "💰 平價"]
    assert "S級" in prompt and "A級" in prompt and "B級" in prompt
    assert "最多5個" in prompt
    assert "不要為了湊滿" in prompt


def test_restaurant_label_generation_fails_open(monkeypatch):
    manager = HugginManager.__new__(HugginManager)
    manager.model = "Qwen/Qwen2.5-72B-Instruct"
    manager.api_key = "hf-test"
    manager.backup_api_key = ""
    manager.openai_api_key = ""
    manager.gemini_api_key = ""
    monkeypatch.setattr(
        manager,
        "_build_client_and_model",
        lambda _model: (_ for _ in ()).throw(TimeoutError("provider timed out")),
    )

    assert manager.generate_restaurant_labels({"評語": "好吃"}) == []
