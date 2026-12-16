import json
import sys
from pathlib import Path
from types import SimpleNamespace


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from myHuggin import HugginManager


def _payload(caption="caption", candidates=None):
    return {
        "instagram": {
            "url": "https://www.instagram.com/reel/example/",
            "author": "author",
            "caption": caption,
            "shop_name": "測試餐廳",
            "address": "台北市測試路1號",
            "dishes": "麵",
        },
        "candidates": candidates
        or [
            {"candidate_id": "C1", "name": "候選一", "score": 0.41},
            {"candidate_id": "C2", "name": "候選二", "score": 0.39},
        ],
    }


class _FakeCompletions:
    def __init__(self, content):
        self.content = content
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))],
            usage=None,
        )


class _FakeClient:
    def __init__(self, content):
        self.completions = _FakeCompletions(content)
        self.chat = SimpleNamespace(completions=self.completions)
        self.timeout = None

    def with_options(self, timeout):
        self.timeout = timeout
        return self


def _manager_with_completion(monkeypatch, content):
    client = _FakeClient(content)
    manager = HugginManager.__new__(HugginManager)
    manager.model = "test-model"
    monkeypatch.setattr(manager, "_build_client_and_model", lambda requested_model=None: (client, "test-model"))
    monkeypatch.setattr(manager, "_log_usage", lambda *args, **kwargs: None)
    manager._arbitration_test_client = client
    return manager


def test_arbitrator_accepts_only_supplied_candidate_id(monkeypatch):
    manager = _manager_with_completion(
        monkeypatch,
        '{"decision":"candidate","candidate_id":"C2","confidence":0.8,"reason_codes":["same_address"],"reason":"地址一致"}',
    )
    result = manager.arbitrate_google_candidates(_payload(), line_user_id="line-user", timeout_seconds=10)
    assert result["decision"] == "candidate"
    assert result["candidate_id"] == "C2"
    calls = manager._arbitration_test_client.completions.calls
    assert len(calls) == 1
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert manager._arbitration_test_client.timeout == 10


def test_arbitrator_rejects_unknown_candidate_id(monkeypatch):
    manager = _manager_with_completion(
        monkeypatch,
        '{"decision":"candidate","candidate_id":"C99","confidence":0.8,"reason_codes":[],"reason":""}',
    )
    result = manager.arbitrate_google_candidates(_payload(), timeout_seconds=10)
    assert result == {"decision": "invalid", "reason": "unknown_candidate_id"}


def test_arbitrator_accepts_none_decision(monkeypatch):
    manager = _manager_with_completion(
        monkeypatch,
        '{"decision":"none","candidate_id":null,"confidence":0.9,"reason_codes":["all_candidates_conflict"],"reason":"都不符合"}',
    )
    assert manager.arbitrate_google_candidates(_payload())["decision"] == "none"


def test_arbitrator_bounds_caption_and_candidate_count(monkeypatch):
    candidates = [{"candidate_id": f"C{index}", "name": f"候選{index}"} for index in range(1, 7)]
    manager = _manager_with_completion(
        monkeypatch,
        '{"decision":"candidate","candidate_id":"C1","confidence":0.7,"reason_codes":[],"reason":""}',
    )
    manager.arbitrate_google_candidates(_payload(caption="x" * 5000, candidates=candidates))
    user_payload = json.loads(manager._arbitration_test_client.completions.calls[0]["messages"][1]["content"])
    assert len(user_payload["instagram"]["caption"]) == 4000
    assert [row["candidate_id"] for row in user_payload["candidates"]] == ["C1", "C2", "C3", "C4", "C5"]


def test_arbitrator_can_select_backup_key_before_its_single_call(monkeypatch):
    client = _FakeClient(
        '{"decision":"candidate","candidate_id":"C2","confidence":0.8,"reason_codes":[],"reason":""}'
    )
    manager = HugginManager.__new__(HugginManager)
    manager.model = "test-model"
    manager.backup_api_key = "backup-key"
    selected = []
    monkeypatch.setenv("GOOGLE_MATCH_LLM_API_KEY_SOURCE", "backup")
    monkeypatch.setattr(
        manager,
        "_build_client_and_model",
        lambda requested_model=None: (_ for _ in ()).throw(AssertionError("primary key selected")),
    )
    monkeypatch.setattr(
        manager,
        "_build_client_and_model_with_key",
        lambda requested_model=None, api_key=None: (selected.append(api_key) or client, "test-model"),
    )
    monkeypatch.setattr(manager, "_log_usage", lambda *args, **kwargs: None)

    result = manager.arbitrate_google_candidates(_payload())

    assert result["candidate_id"] == "C2"
    assert selected == ["backup-key"]
    assert len(client.completions.calls) == 1
