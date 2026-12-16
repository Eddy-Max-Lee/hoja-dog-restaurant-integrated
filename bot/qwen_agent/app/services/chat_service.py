import time
import uuid

from qwen_agent.app.core.config import Settings
from qwen_agent.app.db.repository import ConversationRepository
from qwen_agent.app.models.schemas import AgentChatRequest, ChatResult, ModelChatRequest
from qwen_agent.app.providers.base import Provider
from qwen_agent.app.providers.mock_provider import MockProvider
from qwen_agent.app.providers.real_provider import RealProvider


def build_provider(settings: Settings) -> Provider:
    if settings.provider_mode == "real":
        return RealProvider(settings)
    return MockProvider()


class ChatService:
    def __init__(self, repository: ConversationRepository, provider: Provider):
        self.repository = repository
        self.provider = provider

    async def chat_model(self, request: ModelChatRequest) -> ChatResult:
        session_id = request.session_id or f"sess_{uuid.uuid4().hex[:12]}"
        request_id = f"req_{uuid.uuid4().hex[:12]}"
        prompt = "\n".join(f"{message.role}: {message.content}" for message in request.messages)

        started = time.perf_counter()
        provider_response = await self.provider.chat_model(
            model=request.model,
            messages=request.messages,
            session_id=session_id,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        self.repository.add(
            request_id=request_id,
            session_id=session_id,
            user_id=None,
            mode="model",
            model_name=request.model,
            app_id=None,
            prompt=prompt,
            response=provider_response.reply_text,
            status="success",
            latency_ms=latency_ms,
        )
        return ChatResult(
            reply_text=provider_response.reply_text,
            session_id=session_id,
            request_id=request_id,
            model=request.model,
            usage=provider_response.usage,
        )

    async def chat_agent(self, request: AgentChatRequest) -> ChatResult:
        session_id = request.session_id or f"sess_{uuid.uuid4().hex[:12]}"
        request_id = f"req_{uuid.uuid4().hex[:12]}"

        started = time.perf_counter()
        provider_response = await self.provider.chat_agent(
            app_id=request.app_id,
            prompt=request.prompt,
            session_id=session_id,
            user_id=request.user_id,
            debug=request.debug,
            history=None,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        self.repository.add(
            request_id=request_id,
            session_id=session_id,
            user_id=request.user_id,
            mode="agent",
            model_name=None,
            app_id=request.app_id,
            prompt=request.prompt,
            response=provider_response.reply_text,
            status="success",
            latency_ms=latency_ms,
        )
        return ChatResult(
            reply_text=provider_response.reply_text,
            session_id=session_id,
            request_id=request_id,
            app_id=request.app_id,
            trace_info=provider_response.trace_info,
        )
