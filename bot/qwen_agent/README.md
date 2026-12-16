# Qwen Agent Gateway

Experimental FastAPI gateway for Qwen model calls and Bailian agent calls.

## Features

- Mock-first provider mode for local development
- Optional real provider adapters via environment variables
- Terminal CLI for chatting with a Bailian agent
- SQLite-backed conversation log and session history
- OpenAPI docs from FastAPI

## Install

```bash
python3 -m pip install -r qwen_agent/requirements.txt
```

## CLI Usage

Mock mode one-shot:

```bash
python3 -m qwen_agent.cli \
  --agent-app-id demo-agent \
  --provider-mode mock \
  --message "你好，推薦晚餐"
```

Real mode one-shot:

```bash
export DASHSCOPE_API_KEY="sk-..."
python3 -m qwen_agent.cli \
  --agent-app-id "你的百煉 app_id" \
  --provider-mode real \
  --message "你好，請自我介紹"
```

Real mode interactive chat:

```bash
export DASHSCOPE_API_KEY="sk-..."
python3 -m qwen_agent.cli \
  --agent-app-id "你的百煉 app_id" \
  --provider-mode real
```

Type `/exit` to quit.

## HTTP API

Mock mode is the default:

```bash
uvicorn qwen_agent.app.main:app --reload --port 8000
```

Open Swagger at `http://127.0.0.1:8000/docs`.

## Environment Variables

- `QWEN_AGENT_PROVIDER_MODE=mock|real`
- `QWEN_AGENT_DB_PATH=./qwen_agent.db`
- `QWEN_AGENT_TIMEOUT_SECONDS=20`
- `QWEN_API_KEY=...`
- `QWEN_MODEL_URL=...`
- `BAILIAN_API_KEY=...`
- `BAILIAN_AGENT_URL=...`
- `DASHSCOPE_API_KEY=...`

When `QWEN_AGENT_PROVIDER_MODE=real`, `DASHSCOPE_API_KEY` is the easiest option. `BAILIAN_AGENT_URL` defaults to `https://dashscope.aliyuncs.com`.

## Tests

```bash
pytest qwen_agent/tests/test_cli.py qwen_agent/tests/test_real_provider.py qwen_agent/tests/test_api.py -q
```
