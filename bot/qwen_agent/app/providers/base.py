from dataclasses import dataclass

from qwen_agent.app.models.schemas import ChatMessage


@dataclass(frozen=True)
class ProviderResponse:
    reply_text: str
    usage: dict | None = None
    trace_info: dict | None = None


class Provider:
    async def chat_model(
        self,
        *,
        model: str,
        messages: list[ChatMessage],
        session_id: str,
        temperature: float | None,
        max_tokens: int | None,
    ) -> ProviderResponse:
        raise NotImplementedError

    async def chat_agent(
        self,
        *,
        app_id: str,
        prompt: str,
        session_id: str,
        user_id: str | None,
        debug: bool,
        history: list[ChatMessage] | None = None,
    ) -> ProviderResponse:
        raise NotImplementedError
