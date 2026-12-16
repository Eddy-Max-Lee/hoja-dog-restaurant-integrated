from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class ModelChatRequest(BaseModel):
    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    session_id: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None


class AgentChatRequest(BaseModel):
    app_id: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    session_id: str | None = None
    user_id: str | None = None
    debug: bool = False


class ChatResult(BaseModel):
    reply_text: str
    session_id: str
    request_id: str
    model: str | None = None
    app_id: str | None = None
    usage: dict | None = None
    trace_info: dict | None = None


class ConversationRecord(BaseModel):
    request_id: str
    session_id: str
    user_id: str | None = None
    mode: Literal["model", "agent"]
    model_name: str | None = None
    app_id: str | None = None
    prompt: str
    response: str
    status: str
    latency_ms: int
    created_at: datetime


class SessionHistory(BaseModel):
    session_id: str
    items: list[ConversationRecord]


T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    success: bool
    data: T | None
    error: dict | None
