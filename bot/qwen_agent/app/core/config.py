import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    app_name: str
    provider_mode: str
    db_path: str
    qwen_api_key: str | None
    qwen_model_url: str | None
    bailian_api_key: str | None
    bailian_agent_url: str | None
    request_timeout: float


def get_settings() -> Settings:
    return Settings(
        app_name="Qwen Agent Gateway",
        provider_mode=os.getenv("QWEN_AGENT_PROVIDER_MODE", "mock"),
        db_path=os.getenv("QWEN_AGENT_DB_PATH", "qwen_agent.db"),
        qwen_api_key=os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY"),
        qwen_model_url=os.getenv("QWEN_MODEL_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        bailian_api_key=os.getenv("BAILIAN_API_KEY") or os.getenv("DASHSCOPE_API_KEY"),
        bailian_agent_url=os.getenv("BAILIAN_AGENT_URL") or "https://dashscope.aliyuncs.com",
        request_timeout=float(os.getenv("QWEN_AGENT_TIMEOUT_SECONDS", "20")),
    )
