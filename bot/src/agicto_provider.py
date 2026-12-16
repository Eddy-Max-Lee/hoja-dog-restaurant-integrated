"""AGICTO-first LLM transport.

Owns AGICTO configuration, OpenAI-compatible client construction, completion
calls, response validation and provider metadata. Managers call this module
first and keep their own prompts, parsing, business validation and fallback
providers.

Spec: docs/superpowers/specs/2026-08-27-agicto-first-llm-routing-design.md
"""

import os
import time

try:  # running with src/ on sys.path (linet.py, tests)
    from env_loader import load_env, required_secret
except ImportError:  # pragma: no cover - imported as src.agicto_provider
    try:
        from src.env_loader import load_env, required_secret
    except ImportError:
        def load_env():
            return None

        def required_secret(name):
            raise RuntimeError(f"Set {name} in the shared environment file")


PROVIDER_NAME = "agicto"
DEFAULT_BASE_URL = "https://api.agicto.cn/v1"
DEFAULT_TIMEOUT_SECONDS = 7.0
MIN_TIMEOUT_SECONDS = 3.0
MAX_TIMEOUT_SECONDS = 20.0
# gemini-3.x-flash reasons by default: ~12s per call and truncated JSON under max_tokens.
DEFAULT_REASONING_EFFORT = "low"
_PLACEHOLDER_PREFIX = "REPLACE_WITH_"
_LOG_PREFIX = "agicto fallback"

CONFIG_KEYS = (
    "agicto_api_key",
    "agicto_chat_model",
    "agicto_base_url",
    "agicto_timeout_seconds",
    "agicto_reasoning_effort",
)
CONFIG_CACHE_TTL_SECONDS = 60.0
_config_cache = {"expires_at": 0.0, "values": {}}


def _clean(value):
    text = str(value or "").strip()
    if not text or text.startswith(_PLACEHOLDER_PREFIX):
        return ""
    return text


def _read_global_config():
    """Read the AGICTO keys from hoja_global_config (the admin console table).

    Returns {} when the database or the table is unavailable; AGICTO then falls
    back to environment variables.
    """
    import psycopg2

    conn = psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )
    values = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT config_key, config_value FROM hoja_global_config WHERE config_key = ANY(%s)",
                (list(CONFIG_KEYS),),
            )
            for row in cur.fetchall() or []:
                values[str(row[0])] = str(row[1] or "").strip()
    finally:
        conn.close()
    return values


def invalidate_config_cache():
    _config_cache["expires_at"] = 0.0
    _config_cache["values"] = {}


def _global_config():
    """Admin-console config wins over the environment, like the other LLM
    providers. Cached briefly so one LLM call is not four database queries."""
    now = time.monotonic()
    if _config_cache["expires_at"] > now:
        return _config_cache["values"]
    try:
        values = _read_global_config()
    except Exception as err:
        # Not fatal and not noisy: env config still applies.
        print(f"{_LOG_PREFIX}: provider={PROVIDER_NAME} endpoint=global_config status=skipped reason={type(err).__name__}")
        values = {}
    # Cache failures too, so an unreachable database cannot slow every call.
    _config_cache["values"] = values
    _config_cache["expires_at"] = now + CONFIG_CACHE_TTL_SECONDS
    return values


def _setting(config_key, env_key):
    value = _clean(_global_config().get(config_key))
    if value:
        return value
    load_env()
    return _clean(os.getenv(env_key))


def api_key():
    return _setting("agicto_api_key", "AGICTO_API_KEY")


def chat_model():
    return _setting("agicto_chat_model", "AGICTO_CHAT_MODEL")


def base_url():
    return _setting("agicto_base_url", "AGICTO_BASE_URL") or DEFAULT_BASE_URL


def timeout_seconds():
    raw = _setting("agicto_timeout_seconds", "AGICTO_TIMEOUT_SECONDS")
    try:
        value = float(raw) if raw else DEFAULT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT_SECONDS
    return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, value))


def reasoning_effort():
    """Effort sent to thinking models; "off" omits the field for models that reject it."""
    value = _setting("agicto_reasoning_effort", "AGICTO_REASONING_EFFORT") or DEFAULT_REASONING_EFFORT
    return "" if value.lower() in {"off", "disabled"} else value


def is_configured():
    """AGICTO is enabled only when both key and chat model are real values."""
    return bool(api_key() and chat_model())


def log_failure(endpoint, exc=None, reason=""):
    """Sanitized diagnostic: provider, endpoint, model, status, exception class.

    Never logs the API key, the authorization header or the prompt.
    """
    detail = str(reason or "").strip()
    if exc is not None:
        detail = f"{detail or 'exception'}:{type(exc).__name__}"
    print(
        f"{_LOG_PREFIX}: provider={PROVIDER_NAME} endpoint={str(endpoint or 'chat')} "
        f"model={chat_model() or '-'} status=failed reason={detail or 'unknown'}"
    )


def _build_client(timeout):
    from openai import OpenAI

    return OpenAI(
        base_url=base_url(),
        api_key=api_key(),
        timeout=float(timeout),
        max_retries=0,
    )


def _resolve_timeout(timeout):
    if timeout is None:
        return timeout_seconds()
    try:
        return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, float(timeout)))
    except (TypeError, ValueError):
        return timeout_seconds()


def chat_completion(
    *,
    messages,
    temperature=None,
    max_tokens=None,
    json_response=False,
    endpoint="",
    timeout=None,
):
    """Call AGICTO and return the OpenAI-compatible completion object.

    Raises when AGICTO is unconfigured, the transport fails, or the response
    carries no usable content. Callers that must not raise use
    `try_chat_completion`.
    """
    if not is_configured():
        raise RuntimeError("agicto not configured")

    kwargs = {
        "model": chat_model(),
        "messages": list(messages or []),
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if json_response:
        kwargs["response_format"] = {"type": "json_object"}
    effort = reasoning_effort()
    if effort:
        kwargs["reasoning_effort"] = effort

    completion = _build_client(_resolve_timeout(timeout)).chat.completions.create(**kwargs)
    if not extract_content(completion):
        raise RuntimeError("agicto returned empty content")
    return completion


def try_chat_completion(
    *,
    messages,
    temperature=None,
    max_tokens=None,
    json_response=False,
    endpoint="",
    timeout=None,
):
    """AGICTO attempt that never raises. Returns the completion, or None so the
    caller continues down its pre-existing provider chain."""
    if not is_configured():
        return None
    try:
        return chat_completion(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_response=json_response,
            endpoint=endpoint,
            timeout=timeout,
        )
    except Exception as err:
        log_failure(endpoint, exc=err)
        return None


def extract_content(completion):
    try:
        return str(completion.choices[0].message.content or "").strip()
    except Exception:
        return ""


def try_chat_text(
    *,
    messages,
    temperature=None,
    max_tokens=None,
    endpoint="",
    timeout=None,
):
    """Convenience wrapper for text operations: returns content or ""."""
    completion = try_chat_completion(
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        endpoint=endpoint,
        timeout=timeout,
    )
    if completion is None:
        return ""
    return extract_content(completion)


def extract_body_content(body):
    """Content extraction for raw OpenAI-compatible JSON bodies (async path)."""
    if not isinstance(body, dict):
        return ""
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    return str(message.get("content") or first.get("text") or "").strip()


async def achat_completion_body(
    *,
    messages,
    temperature=None,
    max_tokens=None,
    endpoint="",
    timeout=None,
):
    """Async AGICTO chat completion for the Qwen gateway.

    Returns the parsed response body, or None when AGICTO is unconfigured or
    the call fails, so the caller falls back to its configured upstream.
    """
    if not is_configured():
        return None

    import httpx

    payload = {
        "model": chat_model(),
        "messages": list(messages or []),
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    effort = reasoning_effort()
    if effort:
        payload["reasoning_effort"] = effort

    url =f"{base_url().rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key()}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=_resolve_timeout(timeout)) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
        body = response.json()
    except Exception as err:
        log_failure(endpoint, exc=err)
        return None

    if not extract_body_content(body):
        log_failure(endpoint, reason="empty_content")
        return None
    return body
