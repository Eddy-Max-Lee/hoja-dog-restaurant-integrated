import asyncio

from qwen_agent.cli import run_one_shot_agent_chat
from qwen_agent.app.providers.base import ProviderResponse


class StubProvider:
    def __init__(self) -> None:
        self.calls = []

    async def chat_agent(self, **kwargs):
        self.calls.append(kwargs)
        return ProviderResponse(reply_text="真實 agent 回覆")


def test_run_one_shot_agent_chat_returns_reply_and_tracks_history() -> None:
    provider = StubProvider()

    reply = asyncio.run(
        run_one_shot_agent_chat(
            provider=provider,
            app_id="app-123",
            user_text="你好",
            session_id="sess-1",
            user_id="user-1",
        )
    )

    assert reply == "真實 agent 回覆"
    assert provider.calls[0]["app_id"] == "app-123"
    assert provider.calls[0]["prompt"] == "你好"
    assert provider.calls[0]["session_id"] == "sess-1"
    assert [message.content for message in provider.calls[0]["history"]] == ["你好"]
