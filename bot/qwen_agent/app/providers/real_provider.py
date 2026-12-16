import importlib.util
from pathlib import Path

import httpx

from qwen_agent.app.core.config import Settings
from qwen_agent.app.core.errors import AppError
from qwen_agent.app.models.schemas import ChatMessage
from qwen_agent.app.providers.base import Provider, ProviderResponse


def _load_agicto_provider():
    """Shared AGICTO transport lives in src/; load it without requiring src to
    be a package on sys.path."""
    try:
        from src import agicto_provider as module

        return module
    except Exception:
        pass
    try:
        path = Path(__file__).resolve().parents[3] / "src" / "agicto_provider.py"
        spec = importlib.util.spec_from_file_location("agicto_provider", path)
        if not spec or not spec.loader:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception as err:  # pragma: no cover - defensive
        print(f"agicto fallback: provider=agicto endpoint=import status=failed reason={type(err).__name__}")
        return None


agicto_provider = _load_agicto_provider()


class RealProvider(Provider):
    def __init__(self, settings: Settings):
        self.settings = settings

    async def _try_agicto(
        self,
        *,
        messages: list[dict],
        temperature: float | None,
        max_tokens: int | None,
        endpoint: str,
    ) -> ProviderResponse | None:
        if agicto_provider is None or not agicto_provider.is_configured():
            return None
        body = await agicto_provider.achat_completion_body(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            endpoint=endpoint,
            timeout=self.settings.request_timeout,
        )
        if not body:
            return None
        return ProviderResponse(
            reply_text=agicto_provider.extract_body_content(body),
            usage=body.get("usage"),
            trace_info=body,
        )

    async def chat_model(
        self,
        *,
        model: str,
        messages: list[ChatMessage],
        session_id: str,
        temperature: float | None,
        max_tokens: int | None,
    ) -> ProviderResponse:
        agicto_response = await self._try_agicto(
            messages=[message.model_dump() for message in messages],
            temperature=temperature,
            max_tokens=max_tokens,
            endpoint="qwen_chat_model",
        )
        if agicto_response is not None:
            return agicto_response

        if not self.settings.qwen_api_key or not self.settings.qwen_model_url:
            raise AppError(
                500,
                "provider_config_error",
                "QWEN_API_KEY or QWEN_MODEL_URL is not configured for real mode.",
            )

        payload = {
            "model": model,
            "messages": [message.model_dump() for message in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "session_id": session_id,
        }
        return await self._post(
            url=self.settings.qwen_model_url,
            api_key=self.settings.qwen_api_key,
            payload=payload,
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
        agicto_messages = [
            {"role": message.role, "content": message.content} for message in (history or [])
        ]
        agicto_messages.append({"role": "user", "content": prompt})
        agicto_response = await self._try_agicto(
            messages=agicto_messages,
            temperature=None,
            max_tokens=None,
            endpoint="qwen_chat_agent",
        )
        if agicto_response is not None:
            return agicto_response

        if not self.settings.bailian_api_key or not self.settings.bailian_agent_url:
            raise AppError(
                500,
                "provider_config_error",
                "BAILIAN_API_KEY/DASHSCOPE_API_KEY or BAILIAN_AGENT_URL is not configured for real mode.",
            )

        payload = {"input": self._build_agent_input(prompt=prompt, history=history)}
        metadata = {"session_id": session_id}
        if user_id:
            metadata["user_id"] = user_id
        if metadata:
            payload["metadata"] = metadata
        if debug:
            payload["stream"] = False

        return await self._post(
            url=f"{self.settings.bailian_agent_url.rstrip('/')}/api/v2/apps/agent/{app_id}/compatible-mode/v1/responses",
            api_key=self.settings.bailian_api_key,
            payload=payload,
        )

    async def _post(self, *, url: str, api_key: str, payload: dict) -> ProviderResponse:
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise AppError(502, "upstream_timeout", "Upstream provider timed out.") from exc
        except httpx.HTTPStatusError as exc:
            raise AppError(
                502,
                "upstream_http_error",
                f"Upstream provider returned HTTP {exc.response.status_code}.",
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(502, "upstream_request_error", "Upstream request failed.") from exc

        body = response.json()
        return ProviderResponse(
            reply_text=self._extract_reply_text(body),
            usage=body.get("usage"),
            trace_info=body,
        )

    def _build_agent_input(
        self,
        *,
        prompt: str,
        history: list[ChatMessage] | None,
    ) -> str | list[dict]:
        if not history:
            return prompt

        input_items = []
        for message in history:
            content_type = "output_text" if message.role == "assistant" else "input_text"
            input_items.append(
                {
                    "role": message.role,
                    "content": [{"type": content_type, "text": message.content}],
                }
            )
        return input_items

    def _extract_reply_text(self, body: dict) -> str:
        if body.get("reply_text"):
            return str(body["reply_text"])

        output = body.get("output")
        if isinstance(output, str):
            return output

        if isinstance(output, list):
            texts: list[str] = []
            for item in output:
                for content in item.get("content", []):
                    text = content.get("text")
                    if text:
                        texts.append(str(text))
            if texts:
                return "\n".join(texts)

        return ""
