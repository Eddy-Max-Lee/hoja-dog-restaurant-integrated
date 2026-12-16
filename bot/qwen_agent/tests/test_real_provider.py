import asyncio
import json

import pytest

from qwen_agent.app.core.config import Settings
from qwen_agent.app.models.schemas import ChatMessage
from qwen_agent.app.providers.real_provider import RealProvider


class DummyResponse:
    def __init__(self, payload: dict):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


@pytest.mark.parametrize(
    ("history", "expected_input"),
    [
        (
            None,
            "你好",
        ),
        (
            [
                ChatMessage(role="user", content="你好"),
                ChatMessage(role="assistant", content="嗨"),
                ChatMessage(role="user", content="幫我推薦晚餐"),
            ],
            [
                {"role": "user", "content": [{"type": "input_text", "text": "你好"}]},
                {"role": "assistant", "content": [{"type": "output_text", "text": "嗨"}]},
                {"role": "user", "content": [{"type": "input_text", "text": "幫我推薦晚餐"}]},
            ],
        ),
    ],
)
def test_real_provider_chat_agent_uses_bailian_responses_payload(monkeypatch, history, expected_input) -> None:
    captured = {}

    async def fake_post(self, url, json=None, headers=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return DummyResponse(
            {
                "output": [
                    {
                        "content": [
                            {"type": "output_text", "text": "推薦牛肉麵"}
                        ]
                    }
                ]
            }
        )

    monkeypatch.setattr("httpx.AsyncClient.post", fake_post)

    settings = Settings(
        app_name="Qwen Agent Gateway",
        provider_mode="real",
        db_path=":memory:",
        qwen_api_key=None,
        qwen_model_url="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        bailian_api_key="sk-test",
        bailian_agent_url="https://dashscope.aliyuncs.com",
        request_timeout=20,
    )
    provider = RealProvider(settings)

    reply = asyncio.run(
        provider.chat_agent(
            app_id="app-123",
            prompt="你好",
            session_id="sess-1",
            user_id="user-1",
            debug=False,
            history=history,
        )
    )

    assert reply.reply_text == "推薦牛肉麵"
    assert captured["url"].endswith("/api/v2/apps/agent/app-123/compatible-mode/v1/responses")
    assert captured["json"]["input"] == expected_input
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
