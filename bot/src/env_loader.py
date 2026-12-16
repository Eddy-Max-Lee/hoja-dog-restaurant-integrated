import os
from pathlib import Path


def _parse_line(line):
    if "=" not in line:
        return None, None
    key, value = line.split("=", 1)
    key = key.strip()
    value = value.strip()
    if not key:
        return None, None
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        value = value[1:-1]
    return key, value


def _is_placeholder(value):
    if value is None:
        return True
    text = str(value).strip()
    return (not text) or text.startswith("REPLACE_WITH_")


def load_env():
    if os.getenv("_HOJA_ENV_LOADED") == "1":
        return

    root_env = Path(os.getenv("HOJA_ENV_FILE") or Path(__file__).resolve().parents[2] / ".env")
    candidates = [root_env]

    for env_path in candidates:
        if not env_path.exists():
            continue
        try:
            content = env_path.read_text(encoding="utf-8")
        except OSError as err:
            # Do not crash app boot if .env exists but is not readable.
            print(f"skip env file {env_path}: {err}")
            continue
        for raw in content.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, value = _parse_line(line)
            if not key:
                continue
            current = os.environ.get(key)
            if key not in os.environ or _is_placeholder(current):
                os.environ[key] = value

    os.environ["_HOJA_ENV_LOADED"] = "1"


def required_secret(name):
    load_env()
    value = os.getenv(name, "").strip()
    if not value or _is_placeholder(value):
        raise RuntimeError(f"Set {name} in the shared environment file")
    return value
