from qwen_agent.app.models.schemas import ChatMessage
from qwen_agent.app.providers.base import Provider, ProviderResponse


class MockProvider(Provider):
    async def chat_model(
        self,
        *,
        model: str,
        messages: list[ChatMessage],
        session_id: str,
        temperature: float | None,
        max_tokens: int | None,
    ) -> ProviderResponse:
        user_message = messages[-1].content
        return ProviderResponse(
            reply_text=f"[mock:model] {model} -> {user_message}",
            usage={"input_messages": len(messages)},
        )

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
        return ProviderResponse(
            reply_text=f"[mock:agent] {app_id} -> {prompt}",
            trace_info={"debug": debug, "user_id": user_id},
        )
