import sys
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import linet
import myGeo
from hoja_place_core.legacy import candidate_from_recorder_payload
from hoja_place_core.models import DuplicateScope, ImportResult, PlaceType
from linebot.models import TextSendMessage


@pytest.fixture(autouse=True)
def authorized_import_context(monkeypatch):
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda *a, **kw: "personal:U1")
    previews = {}
    monkeypatch.setattr(linet, "_save_multi_select_state", lambda sid, state: previews.__setitem__(sid, state))
    monkeypatch.setattr(linet, "_get_multi_select_state", lambda sid: previews.get(sid))
    monkeypatch.setattr(linet, "_cleanup_multi_select_state", lambda: None)
    monkeypatch.setattr(linet, "require_access", lambda *a, **k: {"notebook_id": "personal:U1"})
    monkeypatch.setattr(linet, "_notebook_display_name", lambda *_: "測試食記")


class FakeConnection:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class RecordingService:
    def __init__(self, result=None, error=None):
        self.requests = []
        self.result = result or ImportResult(
            place_id="place-1",
            notebook_id="personal:U1",
            place_type=PlaceType.RESTAURANT,
            duplicate_scope=DuplicateScope.NONE,
            source_status="linked",
            api_calls_made=0,
            fields_updated=(),
        )
        self.error = error

    def import_place(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.result


class FakeLineBot:
    def __init__(self):
        self.pushes = []

    def push_message(self, target, message):
        self.pushes.append((target, message))


def recorder_payload():
    return {
        "店家名稱": "山海旅店",
        "店家地址": "花蓮縣測試路 1 號",
        "地圖經度": "23.98",
        "地圖緯度": "121.61",
        "gmap_link": "https://maps.google.com/?q=hotel",
        "貼文連結": "https://instagram.com/reel/ABC/",
        "貼文作者": "traveler",
        "Google星等": "4.7",
        "Google評價": "整體評價摘要",
        "google_good_review": "景色很好",
        "google_bad_review": "隔音普通",
        "google_gemini_summary": "Google AI 摘要",
        "google_gemini_summary_source": "review",
        "google_gemini_disclosure": "Google 提供",
        "google_super_bad_review": "近期有人反映噪音",
        "google_review_suspicion_score": 3,
        "你的評價": "朋友推薦，下次想住",
        "promo_summary": "平日住宿優惠",
        "primary_type": "hotel",
        "types": ["hotel", "lodging"],
        "_selected_place_id": "ChIJ-hotel",
        "detail_json": {"parkingOptions": {"freeParkingLot": True}},
    }


DUPLICATE_WARNING = "這家已經存過了，小心不要把朋友傳給你的貼文又回傳給他"


def _import_result(scope):
    return ImportResult(
        place_id="place-1",
        notebook_id="personal:U1",
        place_type=PlaceType.ATTRACTION,
        duplicate_scope=scope,
        source_status="linked",
        api_calls_made=0,
        fields_updated=(),
    )


@pytest.mark.parametrize(
    "scope",
    [DuplicateScope.NOTEBOOK_SOURCE, DuplicateScope.NOTEBOOK_PLACE],
)
def test_notebook_duplicate_warning_is_the_first_line_for_source_and_place(scope):
    messages = linet.build_place_reply(_import_result(scope), recorder_payload())

    assert isinstance(messages[0], TextSendMessage)
    assert messages[0].text == DUPLICATE_WARNING


@pytest.mark.parametrize(
    "scope",
    [DuplicateScope.GLOBAL_SOURCE, DuplicateScope.GLOBAL_PLACE],
)
def test_global_reuse_never_emits_the_notebook_duplicate_warning(scope):
    messages = linet.build_place_reply(_import_result(scope), recorder_payload())

    assert DUPLICATE_WARNING not in "\n".join(
        getattr(message, "text", "") for message in messages
    )


def test_low_confidence_type_confirmation_offers_all_public_types():
    message = linet.build_place_type_confirmation("請確認地點類型", "tg_type|sid=abc")
    actions = message.quick_reply.items

    assert [action.action.label for action in actions] == ["餐廳", "景點", "飯店"]
    assert [action.action.data for action in actions] == [
        "tg_type|sid=abc|type=restaurant",
        "tg_type|sid=abc|type=attraction",
        "tg_type|sid=abc|type=hotel",
    ]


@pytest.mark.parametrize(
    "type_data",
    [
        {"types": []},
        {"types": ["restaurant", "hotel"]},
    ],
    ids=["unknown", "ambiguous"],
)
def test_unknown_or_ambiguous_classification_persists_context_before_import(monkeypatch, type_data):
    saved = []
    imported = []
    row = recorder_payload() | type_data
    row.pop("primary_type", None)
    monkeypatch.setattr(linet, "_save_pending_text_state", lambda sid, state: saved.append((sid, state)))
    monkeypatch.setattr(linet, "handle_database_operations", lambda *args, **kwargs: imported.append(args))

    message = linet._finalize_pending_place_import(
        {
            "_pending_place_import": {
                "user_id": "U1",
                "row": row,
                "log_context": {"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
                "platform": "IG",
                "source_url": "https://instagram.com/reel/ABC/",
            }
        }
    )

    assert len(saved) == 1
    assert imported == []
    assert [item.action.data.rsplit("=", 1)[-1] for item in message.quick_reply.items] == [
        "restaurant", "attraction", "hotel"
    ]


def test_low_confidence_preview_defers_quota_and_type_choice_until_save(monkeypatch):
    charges = []
    saved = []
    bot = FakeLineBot()
    row = recorder_payload() | {"types": []}
    row.pop("primary_type", None)
    reply = {
        "quota_success": True,
        "place_data": row,
        "_pending_place_import": {
            "user_id": "U1",
            "row": row,
            "log_context": {"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
            "platform": "IG",
            "source_url": row["貼文連結"],
        },
    }
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: reply)
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda _user: True)
    monkeypatch.setattr(linet, "_should_block_for_daily_quota", lambda *_: False)
    monkeypatch.setattr(linet, "_increment_daily_quota_usage", lambda *args: charges.append(args))
    monkeypatch.setattr(linet, "_save_pending_text_state", lambda sid, state: saved.append((sid, state)))

    linet._run_url_message_job(bot, "U1", row["貼文連結"], "U1", quota_line_user_id="U1")

    assert charges == []
    assert saved == []
    assert bot.pushes[-1][1].quick_reply is not None


def test_preview_does_not_spend_or_reserve_link_quota(monkeypatch):
    saved = []
    bot = FakeLineBot()
    row = recorder_payload() | {"types": []}
    row.pop("primary_type", None)
    reply = {
        "quota_success": True,
        "_pending_place_import": {"user_id": "U1", "row": row},
    }
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: reply)
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda _user: True)
    monkeypatch.setattr(linet, "_should_block_for_daily_quota", lambda *_: True)
    monkeypatch.setattr(linet, "_increment_daily_quota_usage", lambda *_: pytest.fail("must not charge"))
    monkeypatch.setattr(linet, "_save_pending_text_state", lambda *args: saved.append(args))

    linet._run_url_message_job(bot, "U1", row["貼文連結"], "U1", quota_line_user_id="U1")

    assert saved == []
    assert isinstance(bot.pushes[-1][1], linet.FlexSendMessage)


def test_confirmation_claim_is_single_use_ttl_bound_and_removes_memory_copy(monkeypatch):
    state = {"pending_kind": "place_type_confirmation"}
    claimed = [state, None]
    monkeypatch.setattr(linet, "_claim_place_type_confirmation_state", lambda _sid, *_context: claimed.pop(0))
    monkeypatch.setattr(linet, "_confirmation_context_matches", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(linet, "apply_place_type_confirmation", lambda *args, **kwargs: [TextSendMessage("stored")])
    linet.PENDING_TEXT_STATE["claim-once"] = state

    first = linet.consume_place_type_confirmation(
        "claim-once", "hotel", {"user_id": "U1", "actor_line_user_id": "U1", "chat_type": "user"}
    )
    with pytest.raises(KeyError):
        linet.consume_place_type_confirmation(
            "claim-once", "hotel", {"user_id": "U1", "actor_line_user_id": "U1", "chat_type": "user"}
        )

    assert first[0].text == "stored"
    assert "claim-once" not in linet.PENDING_TEXT_STATE


def test_expired_type_confirmation_is_removed_from_memory_before_a_new_prompt():
    linet.PENDING_TEXT_STATE["expired-type"] = {
        "pending_kind": "place_type_confirmation",
        "expires_at": 0,
    }

    linet._cleanup_expired_place_type_confirmation_memory()

    assert "expired-type" not in linet.PENDING_TEXT_STATE


def test_confirmation_rejects_a_callback_from_another_actor_or_chat(monkeypatch):
    state = {
        "pending_kind": "place_type_confirmation",
        "user_id": "g_G1",
        "log_context": {
            "actor_line_user_id": "U-owner",
            "chat_type": "group",
            "chat_group_id": "G1",
        },
    }
    monkeypatch.setattr(linet, "_claim_place_type_confirmation_state", lambda _sid, *_context: state)
    monkeypatch.setattr(linet, "apply_place_type_confirmation", lambda *_args, **_kwargs: pytest.fail("must not import"))

    with pytest.raises(PermissionError):
        linet.consume_place_type_confirmation(
            "cross-user",
            "restaurant",
            {"user_id": "g_G1", "actor_line_user_id": "U-attacker", "chat_type": "group", "chat_group_id": "G1"},
        )


def test_unauthorized_claim_does_not_consume_session_and_rightful_actor_can_confirm(monkeypatch):
    result = _import_result(DuplicateScope.NONE)
    state = {
        "pending_kind": "place_type_confirmation",
        "user_id": "g_G1",
        "row": recorder_payload(),
        "log_context": {
            "actor_line_user_id": "U-owner",
            "chat_type": "group",
            "chat_group_id": "G1",
        },
    }
    sessions = {"session": state}
    imports = []

    def atomic_claim(session_id, callback_context):
        candidate = sessions.get(session_id)
        if not candidate or not linet._confirmation_context_matches(candidate, callback_context):
            return None
        return sessions.pop(session_id)

    monkeypatch.setattr(linet, "_claim_place_type_confirmation_state", atomic_claim)
    monkeypatch.setattr(linet, "handle_database_operations", lambda *args, **kwargs: imports.append(args) or result)

    with pytest.raises(KeyError):
        linet.consume_place_type_confirmation(
            "session",
            "hotel",
            {"user_id": "g_G1", "actor_line_user_id": "U-attacker", "chat_type": "group", "chat_group_id": "G1"},
        )
    messages = linet.consume_place_type_confirmation(
        "session",
        "hotel",
        {"user_id": "g_G1", "actor_line_user_id": "U-owner", "chat_type": "group", "chat_group_id": "G1"},
    )

    assert len(imports) == 1
    assert messages[0].text.startswith("🍽️ 山海旅店")


def test_new_confirmation_proactively_purges_a_bounded_batch_of_expired_db_sessions(monkeypatch):
    purges = []
    saved = []
    row = recorder_payload() | {"types": []}
    row.pop("primary_type", None)
    monkeypatch.setattr(linet, "_purge_expired_place_type_confirmation_states", lambda: purges.append(True))
    monkeypatch.setattr(linet, "_save_pending_text_state", lambda sid, state: saved.append((sid, state)))

    linet._finalize_pending_place_import(
        {"_pending_place_import": {"user_id": "U1", "row": row}}
    )

    assert purges == [True]
    assert saved[0][1]["pending_kind"] == "place_type_confirmation"


def test_expired_unclicked_confirmation_rows_are_purged_in_a_bounded_db_delete(monkeypatch):
    executed = []

    class Cursor:
        rowcount = 3

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params):
            executed.append((query, params))

    class Connection:
        def __init__(self):
            self.cursor_instance = Cursor()
            self.committed = False
            self.closed = False

        def cursor(self):
            return self.cursor_instance

        def commit(self):
            self.committed = True

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(linet, "_get_db_connection", lambda: connection)
    monkeypatch.setattr(linet, "_ensure_pending_text_table", lambda _conn: None)

    removed = linet._purge_expired_place_type_confirmation_states()

    sql, params = executed[0]
    assert removed == 3
    assert connection.committed is True and connection.closed is True
    assert "WITH expired AS" in sql and "LIMIT %s" in sql
    assert params[-1] == linet.PLACE_TYPE_CONFIRMATION_PURGE_BATCH_SIZE


def test_atomic_claim_sql_binds_callback_actor_and_chat_before_delete(monkeypatch):
    executed = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params):
            executed.append((query, params))

        def fetchone(self):
            return None

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(linet, "_get_db_connection", Connection)
    monkeypatch.setattr(linet, "_ensure_pending_text_table", lambda _conn: None)

    state = linet._claim_place_type_confirmation_state(
        "sid",
        {"user_id": "g_G1", "actor_line_user_id": "U-owner", "chat_type": "group", "chat_group_id": "G1"},
    )

    claim_sql, claim_params = executed[1]
    assert state is None
    assert "payload #>> '{log_context,actor_line_user_id}'" in claim_sql
    assert claim_params[-4:] == ("g_G1", "U-owner", "group", "G1")


def test_type_confirmation_callback_does_not_charge_link_quota_again(monkeypatch):
    result = _import_result(DuplicateScope.NONE)
    state = {
        "pending_kind": "place_type_confirmation",
        "user_id": "U1",
        "row": recorder_payload(),
        "log_context": {"actor_line_user_id": "U1", "chat_type": "user"},
    }
    monkeypatch.setattr(linet, "_claim_place_type_confirmation_state", lambda _sid, *_context: state)
    monkeypatch.setattr(linet, "handle_database_operations", lambda *args, **kwargs: result)
    monkeypatch.setattr(
        linet,
        "_increment_daily_quota_usage",
        lambda *_args: pytest.fail("a type callback must not charge the link quota"),
    )

    messages = linet.consume_place_type_confirmation(
        "already-charged",
        "attraction",
        {"user_id": "U1", "actor_line_user_id": "U1", "chat_type": "user"},
    )

    assert messages[0].text.startswith("🍽️ 山海旅店")


def test_type_confirmation_persists_selected_type_through_shared_import(monkeypatch):
    selected = []
    result = _import_result(DuplicateScope.NONE)
    state = {
        "row": recorder_payload(),
        "user_id": "U1",
        "log_context": {"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
        "platform": "IG",
        "source_url": "https://instagram.com/reel/ABC/",
    }
    monkeypatch.setattr(linet, "handle_database_operations", lambda *args, **kwargs: selected.append(kwargs["requested_type"]) or result)
    monkeypatch.setattr(linet, "_delete_pending_text_state", lambda _sid: None)

    messages = linet.apply_place_type_confirmation("abc", state, "hotel")

    assert selected == [PlaceType.HOTEL]
    assert messages[0].text.startswith("🍽️ 山海旅店")


def test_url_job_defers_duplicate_detection_to_explicit_save(monkeypatch):
    calls = []
    bot = FakeLineBot()
    result = _import_result(DuplicateScope.NOTEBOOK_PLACE)
    reply = {
        "place_data": recorder_payload(),
        "restaurant_data": recorder_payload(),
        "gmap_link": recorder_payload()["gmap_link"],
        "_pending_place_import": {
            "user_id": "U1",
            "row": recorder_payload(),
            "log_context": {"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
            "platform": "IG",
            "source_url": "https://instagram.com/reel/ABC/",
        },
    }
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: reply)
    monkeypatch.setattr(linet, "handle_database_operations", lambda *args, **kwargs: calls.append(args) or result)
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda **kwargs: "personal:U1")
    monkeypatch.setattr(linet, "_build_restaurant_detail_url", lambda *args, **kwargs: "")
    monkeypatch.setattr(linet, "_build_food_journal_url", lambda *args, **kwargs: "")
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda *_: False)
    monkeypatch.setattr(linet, "_build_super_bad_reply", lambda *_: None)

    linet._run_url_message_job(bot, "U1", "https://instagram.com/reel/ABC/", "U1")

    assert calls == []
    assert DUPLICATE_WARNING not in bot.pushes[0][1].text
    assert isinstance(bot.pushes[-1][1], linet.FlexSendMessage)


def test_candidate_from_recorder_payload_maps_identity_type_coordinates_and_details():
    candidate = candidate_from_recorder_payload(recorder_payload())

    assert candidate.display_name == "山海旅店"
    assert candidate.address == "花蓮縣測試路 1 號"
    assert candidate.latitude == 23.98
    assert candidate.longitude == 121.61
    assert candidate.place_type is PlaceType.HOTEL
    assert candidate.provider == "google_maps"
    assert candidate.provider_place_id == "ChIJ-hotel"
    assert candidate.google_maps_url == "https://maps.google.com/?q=hotel"
    assert candidate.provider_cache_fields["detail_json"]["parkingOptions"]["freeParkingLot"] is True
    assert candidate.provider_cache_fields["google_types"] == ["hotel", "lodging"]
    forbidden_global_keys = {
        "google_review", "google_good_review", "google_bad_review",
        "user_review", "promo_summary",
    }
    assert forbidden_global_keys.isdisjoint(candidate.fields)
    assert forbidden_global_keys.isdisjoint(candidate.source_fields)
    assert candidate.fields == {}
    assert candidate.private_fields == {"user_review": "朋友推薦，下次想住"}
    assert candidate.provider_cache_fields["google_review"] == "整體評價摘要"
    assert candidate.provider_cache_fields["google_good_review"] == "景色很好"
    assert candidate.provider_cache_fields["google_bad_review"] == "隔音普通"
    assert candidate.provider_cache_fields["google_gemini_summary"] == "Google AI 摘要"
    assert candidate.provider_cache_fields["google_super_bad_review"] == "近期有人反映噪音"
    assert candidate.provider_cache_fields["google_review_suspicion_score"] == 3
    assert candidate.provider_cache_fields["promo_summary"] == "平日住宿優惠"
    assert candidate.provider_cache_ttl_seconds > 0
    assert "source_summary" not in candidate.source_fields


def test_handle_database_operations_imports_current_notebook_without_legacy_write(monkeypatch):
    connection = FakeConnection()
    service = RecordingService()
    monkeypatch.setattr(linet, "_get_db_connection", lambda: connection)
    monkeypatch.setattr(linet, "create_place_import_service", lambda conn: service)
    monkeypatch.setattr(linet, "_legacy_mirror_table", lambda *_: "")
    monkeypatch.setattr(
        linet,
        "DatabaseManager",
        lambda *_: pytest.fail("a version-2 notebook must not mirror to legacy storage"),
    )
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)

    result = linet.handle_database_operations(
        "U1",
        recorder_payload(),
        log_context={"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
        log_platform="instagram",
        source_url="https://instagram.com/reel/ABC/",
    )

    assert result is service.result
    assert len(service.requests) == 1
    import_request = service.requests[0]
    assert import_request.notebook_id == "personal:U1"
    assert import_request.actor_user_id == "U1"
    assert import_request.source_url == "https://instagram.com/reel/ABC/"
    assert import_request.candidate.display_name == "山海旅店"
    assert connection.closed is True


def test_dual_write_runs_legacy_insert_once_after_normalized_success(monkeypatch):
    events = []
    service = RecordingService()
    connection = FakeConnection()

    class FakeLegacyManager:
        def __init__(self, table):
            self.table = table

        def check_and_create_table(self):
            events.append("legacy_schema")

        def has_location_id(self, location_id):
            events.append(("legacy_lookup", location_id))
            return False

        def insert_data_into_db(self, payload):
            events.append(("legacy_insert", payload))

        def close(self):
            events.append("legacy_close")

    def import_place(request):
        events.append("normalized_import")
        return service.result

    service.import_place = import_place
    monkeypatch.setattr(linet, "_get_db_connection", lambda: connection)
    monkeypatch.setattr(linet, "create_place_import_service", lambda conn: service)
    monkeypatch.setattr(linet, "DatabaseManager", FakeLegacyManager)
    monkeypatch.setattr(linet, "_legacy_mirror_table", lambda conn, notebook_id, user_id: user_id)
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)

    linet.handle_database_operations(
        "U1",
        recorder_payload(),
        log_context={"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
    )

    assert events.count("normalized_import") == 1
    assert len([event for event in events if isinstance(event, tuple) and event[0] == "legacy_insert"]) == 1
    assert events.index("normalized_import") < events.index("legacy_schema")
    assert events[-1] == "legacy_close"


class FakeNotebookCursor:
    def __init__(self, row):
        self.row = row
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query, params):
        self.queries.append((query, params))

    def fetchone(self):
        return self.row


class FakeNotebookConnection:
    def __init__(self, row):
        self.cursor_obj = FakeNotebookCursor(row)

    def cursor(self):
        return self.cursor_obj


def test_version_one_notebook_mirrors_into_its_own_legacy_table(monkeypatch):
    monkeypatch.delenv("HOJA_PLACE_DUAL_WRITE", raising=False)
    monkeypatch.setattr(
        linet,
        "_resolve_storage_table_for_write",
        lambda *_: pytest.fail("a registered notebook must use its own source table"),
    )
    conn = FakeNotebookConnection(("U1_138205c1", 1))

    assert linet._legacy_mirror_table(conn, "personal:U1:138205c1", "U1") == "U1_138205c1"
    assert conn.cursor_obj.queries[0][1] == ("personal:U1:138205c1",)


def test_version_two_notebook_skips_legacy_unless_forced(monkeypatch):
    conn = FakeNotebookConnection(("U1_138205c1", 2))

    monkeypatch.delenv("HOJA_PLACE_DUAL_WRITE", raising=False)
    assert linet._legacy_mirror_table(conn, "personal:U1:138205c1", "U1") == ""

    monkeypatch.setenv("HOJA_PLACE_DUAL_WRITE", "true")
    assert linet._legacy_mirror_table(conn, "personal:U1:138205c1", "U1") == "U1_138205c1"


def test_unregistered_notebook_falls_back_to_current_write_table(monkeypatch):
    monkeypatch.setattr(linet, "_resolve_storage_table_for_write", lambda user_id: f"{user_id}_current")

    assert linet._legacy_mirror_table(FakeNotebookConnection(None), "personal:U1", "U1") == "U1_current"


def test_existing_legacy_row_is_not_inserted_again(monkeypatch):
    inserted = []

    class ExistingLegacyManager:
        def __init__(self, table):
            pass

        def check_and_create_table(self):
            pass

        def has_location_id(self, location_id):
            return location_id == "loc-1"

        def insert_data_into_db(self, payload):
            inserted.append(payload)

        def close(self):
            pass

    service = RecordingService()
    monkeypatch.setattr(linet, "_get_db_connection", lambda: FakeConnection())
    monkeypatch.setattr(linet, "create_place_import_service", lambda conn: service)
    monkeypatch.setattr(linet, "_legacy_mirror_table", lambda *_: "U1_138205c1")
    monkeypatch.setattr(linet, "DatabaseManager", ExistingLegacyManager)
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)

    linet.handle_database_operations(
        "U1",
        {**recorder_payload(), "location_id": "loc-1"},
        log_context={"notebook_id": "personal:U1:138205c1", "actor_line_user_id": "U1"},
    )

    assert inserted == []


def test_normalized_failure_prevents_legacy_write_and_closes_connection(monkeypatch):
    connection = FakeConnection()
    service = RecordingService(error=RuntimeError("normalized unavailable"))
    monkeypatch.setenv("HOJA_PLACE_DUAL_WRITE", "true")
    monkeypatch.setattr(linet, "_get_db_connection", lambda: connection)
    monkeypatch.setattr(linet, "create_place_import_service", lambda conn: service)
    monkeypatch.setattr(
        linet,
        "DatabaseManager",
        lambda *_: pytest.fail("legacy write must not run after normalized failure"),
    )
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)

    with pytest.raises(RuntimeError, match="normalized unavailable"):
        linet.handle_database_operations(
            "U1",
            recorder_payload(),
            log_context={"notebook_id": "personal:U1", "actor_line_user_id": "U1"},
        )

    assert connection.closed is True


def test_missing_context_uses_personal_notebook_and_payload_source(monkeypatch):
    connection = FakeConnection()
    service = RecordingService()
    monkeypatch.setattr(linet, "_get_db_connection", lambda: connection)
    monkeypatch.setattr(linet, "create_place_import_service", lambda conn: service)
    monkeypatch.setattr(linet, "_legacy_mirror_table", lambda *_: "")
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)

    linet.handle_database_operations("U1", recorder_payload())

    request = service.requests[0]
    assert request.notebook_id == "personal:U1"
    assert request.actor_user_id == "U1"
    assert request.source_url == "https://instagram.com/reel/ABC/"


def test_group_non_url_write_passes_canonical_notebook_and_line_actor(monkeypatch):
    started = []

    class CapturingThread:
        def __init__(self, target, args=(), kwargs=None, **_options):
            self.target = target
            self.args = args
            self.kwargs = kwargs or {}

        def start(self):
            started.append((self.target, self.args, self.kwargs))

    class FakeGeoManager:
        def enrich_restaurant_with_google(self, **_kwargs):
            return {
                "shop_name": "群組景點",
                "google_address": "台北市群組路 1 號",
                "rating": "4.5",
                "reservation_info": "不知道",
                "latitude": "25.0",
                "longitude": "121.5",
                "gmap_link": "https://maps.google.com/?q=group-place",
                "primary_type": "tourist_attraction",
                "types": ["tourist_attraction"],
            }

    monkeypatch.setattr(
        linet,
        "_extract_restaurant_candidates_from_text",
        lambda *_args, **_kwargs: {
            "candidates": [{"name": "群組景點", "address": "台北市群組路 1 號"}],
            "reply": "",
            "intent": "restaurant_intro",
            "is_high_tier": False,
            "search_keywords": [],
        },
    )
    monkeypatch.setattr(linet, "GeoManager", FakeGeoManager)
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda **_kwargs: "group:G123")
    monkeypatch.setattr(
        linet,
        "_build_restaurant_success_message",
        lambda *_args, **_kwargs: [linet.TextSendMessage("ok")],
    )
    monkeypatch.setattr(linet.threading, "Thread", CapturingThread)

    linet._try_handle_non_url_restaurant_text(
        "群組景點 台北市群組路 1 號",
        "g_legacy_table",
        "group",
        actor_line_user_id="U-ACTOR",
        group_id="G123",
        group_name="出遊群",
    )

    assert len(started) == 1
    target, args, _kwargs = started[0]
    assert target is linet.handle_database_operations
    assert args[0] == "g_legacy_table"
    assert args[2]["notebook_id"] == "group:G123"
    assert args[2]["actor_line_user_id"] == "U-ACTOR"


def test_google_detail_types_reach_normalized_candidate(monkeypatch):
    place = {
        "id": "hotel-place-id",
        "displayName": {"text": "山海旅店"},
        "formattedAddress": "花蓮縣測試路 1 號",
        "location": {"latitude": 23.98, "longitude": 121.61},
        "rating": 4.7,
        "userRatingCount": 88,
        "types": ["hotel", "lodging"],
        "primaryType": "hotel",
        "googleMapsUri": "https://www.google.com/maps/place/?q=place_id:hotel-place-id",
        "reviews": [],
    }

    class FakeMapsClient:
        def geocode(self, *_args, **_kwargs):
            return [{"geometry": {"location": {"lat": 23.98, "lng": 121.61}}}]

    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)
    manager._gmaps_client = FakeMapsClient()
    manager.google_maps_api_key = "test-key"
    manager.google_maps_api_key_source = "test"
    manager._places_new_text_search = lambda *_args, **_kwargs: [dict(place)]
    manager._places_new_details = lambda _place_id: dict(place)
    manager._fallback_with_amap = lambda result, *_args: result
    manager._fallback_geocode_nominatim = lambda *_args: None
    monkeypatch.setenv("GOOGLE_MATCH_LLM_MODE", "off")

    google_meta = manager.enrich_restaurant_with_google(
        "山海旅店",
        "花蓮縣測試路 1 號",
        attach_super_bad=False,
    )
    payload = {
        "店家名稱": google_meta["shop_name"],
        "店家地址": google_meta["google_address"],
        "地圖經度": google_meta["latitude"],
        "地圖緯度": google_meta["longitude"],
        "gmap_link": google_meta["gmap_link"],
    }
    linet._attach_detail_fields(payload, google_meta)

    candidate = candidate_from_recorder_payload(payload)
    assert google_meta["primary_type"] == "hotel"
    assert payload["types"] == ["hotel", "lodging"]
    assert candidate.place_type is PlaceType.HOTEL
    assert candidate.provider_place_id == "hotel-place-id"
