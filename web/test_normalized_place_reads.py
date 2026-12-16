import web.main as main
import pytest
import psycopg2


class RecordingCursor:
    def __init__(self, rows, calls):
        self.rows = rows
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, query, params=None):
        self.calls.append((str(query), params))

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class RecordingConnection:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.commits = 0

    def cursor(self, *args, **kwargs):
        return RecordingCursor(self.rows, self.calls)

    def commit(self):
        self.commits += 1

    def close(self):
        pass


def _normalized_row(**overrides):
    row = {
        "place_id": "p1",
        "notebook_place_id": "np1",
        "place_type": "attraction",
        "display_name": "國立故宮博物院",
        "formatted_address": "台北市士林區至善路二段221號",
        "latitude": 25.1024,
        "longitude": 121.5485,
        "canonical_data_json": {"rating": 4.7},
        "user_note": "週一休館",
        "visit_status": "planned",
    }
    row.update(overrides)
    return row


def test_normalized_reader_joins_notebook_places_and_serializes_generic_fields():
    conn = RecordingConnection([_normalized_row()])

    rows = main._fetch_places_for_notebook(conn, "personal:U1")

    query, params = conn.calls[0]
    assert "FROM hoja_notebook_places AS np" in query
    assert "JOIN hoja_places AS p ON p.place_id = np.place_id" in query
    assert "np.notebook_id = %s" in query
    assert "p.merged_into_place_id IS NULL" in query
    assert "ORDER BY COALESCE(np.sort_order, 2147483647), np.created_at" in query
    assert params == ("personal:U1",)
    assert {key: rows[0][key] for key in {
        "placeId", "notebookPlaceId", "placeType", "title", "address", "lat", "lng",
        "canonicalData", "userNote", "visitStatus",
    }} == {
        "placeId": "p1",
        "notebookPlaceId": "np1",
        "placeType": "attraction",
        "title": "國立故宮博物院",
        "address": "台北市士林區至善路二段221號",
        "lat": 25.1024,
        "lng": 121.5485,
        "canonicalData": {"rating": 4.7},
        "userNote": "週一休館",
        "visitStatus": "planned",
    }


def test_normalized_serializer_exposes_legacy_card_read_aliases_from_safe_data():
    row = _normalized_row(
        canonical_data_json={
            "googleMapsUri": "https://maps.google.com/?cid=1",
            "description": "館藏與展覽",
            "rating": 4.8,
            "userRatingCount": 321,
            "openingHoursText": "09:00–17:00",
        },
        source_url="https://instagram.com/p/example",
        source_author="museum_team",
        source_summary="官方展覽資訊",
    )

    serialized = main._serialize_place_row(row)

    assert serialized["locationId"] == "p1"
    assert serialized["googleUrl"] == "https://maps.google.com/?cid=1"
    assert serialized["description"] == "館藏與展覽"
    assert serialized["googleRating"] == 4.8
    assert serialized["googleRatingCount"] == 321
    assert serialized["openingHoursText"] == "09:00–17:00"
    assert serialized["postUrl"] == "https://instagram.com/p/example"
    assert serialized["creator"] == "museum_team"


def test_normalized_reader_only_accepts_supported_place_type_filters():
    conn = RecordingConnection([])

    main._fetch_places_for_notebook(conn, "group:G1", "hotel")

    query, params = conn.calls[0]
    assert "AND p.place_type = %s" in query
    assert params == ("group:G1", "hotel")

    conn = RecordingConnection([])
    main._fetch_places_for_notebook(conn, "group:G1", "private-data")
    query, params = conn.calls[0]
    assert "AND p.place_type = %s" not in query
    assert params == ("group:G1",)


def test_storage_version_two_uses_normalized_reader_and_invalid_values_stay_legacy(monkeypatch):
    normalized = []
    legacy = []
    conn = object()
    monkeypatch.setattr(main, "_fetch_places_for_notebook", lambda *args: normalized.append(args) or ["normalized"])
    monkeypatch.setattr(main, "_fetch_legacy_locations_for_notebook", lambda *args: legacy.append(args) or ["legacy"])
    monkeypatch.setenv("HOJA_PLACE_READ_CUTOVER_READY", "true")

    assert main._fetch_locations_for_notebook(conn, "U1", {"notebook_id": "personal:U1", "storage_version": 2}) == ["normalized"]
    assert normalized == [(conn, "personal:U1", "all")]
    assert main._fetch_locations_for_notebook(conn, "U1", {"notebook_id": "personal:U1", "storage_version": "unexpected"}) == ["legacy"]
    assert main._fetch_locations_for_notebook(conn, "U1", {"notebook_id": "personal:U1"}) == ["legacy"]
    assert len(legacy) == 2


def test_notebook_registry_runtime_check_is_read_only():
    conn = RecordingConnection([])

    main._ensure_notebook_registry_table(conn)

    queries = [query for query, _params in conn.calls]
    joined = "\n".join(queries)
    assert joined.lstrip().startswith("SELECT")
    assert "FROM hoja_notebooks" in joined
    assert "LIMIT 0" in joined
    assert not any(keyword in joined.upper() for keyword in ("CREATE", "ALTER", "UPDATE"))
    assert conn.commits == 0


class ResolverConnection:
    def __init__(self, rows):
        self.rows = list(rows)
        self.calls = []

    def cursor(self, *args, **kwargs):
        return RecordingCursor([self.rows.pop(0)] if self.rows else [], self.calls)


def test_notebook_resolution_preserves_storage_version_and_rejects_invalid_id(monkeypatch):
    monkeypatch.setattr(main, "_upsert_personal_notebook", lambda *_args: None)
    monkeypatch.setattr(main, "_ensure_notebook_hidden_table", lambda *_args: None)
    monkeypatch.setattr(main, "_ensure_notebook_members_table", lambda *_args: None)
    primary = ResolverConnection([{
        "notebook_id": "personal:U1", "notebook_type": "personal",
        "owner_user_id": "U1", "storage_version": 2,
    }])
    assert main._resolve_notebook(primary, "U1", "personal:U1")["storage_version"] == 2
    assert "storage_version" in primary.calls[0][0]
    invalid = ResolverConnection([])
    assert main._resolve_notebook(invalid, "U1", "invalid:notebook:id") is None
    assert invalid.calls == []


@pytest.mark.parametrize(
    ("storage_version", "expected_locations", "expected_reader"),
    [
        (2, [{"placeId": "normalized"}], "normalized"),
        (1, [{"locationId": "legacy"}], "legacy"),
    ],
)
def test_get_locations_route_selects_the_notebook_storage_reader(
    monkeypatch, storage_version, expected_locations, expected_reader,
):
    conn = RecordingConnection([])
    reads = []
    notebook = {
        "notebook_id": "personal:U1", "notebook_type": "personal",
        "source_table_name": "legacy_u1", "storage_version": storage_version,
    }
    monkeypatch.setattr(main, "_get_db_connection", lambda: conn)
    monkeypatch.setattr(main, "_current_user_id", lambda: "U1")
    monkeypatch.setattr(main, "_resolve_notebook", lambda *_args: notebook)
    monkeypatch.setattr(main, "_fetch_places_for_notebook", lambda *args: reads.append("normalized") or [{"placeId": "normalized"}])
    monkeypatch.setattr(main, "_fetch_legacy_locations_for_notebook", lambda *args: reads.append("legacy") or [{"locationId": "legacy"}])
    if storage_version == 2:
        monkeypatch.setenv("HOJA_PLACE_READ_CUTOVER_READY", "true")

    client = main.app.test_client()
    response = client.get("/get_locations?line_user_id=U1&notebook_id=personal:U1")

    assert response.status_code == 200
    assert response.get_json()["locations"] == expected_locations
    assert reads == [expected_reader]


def test_poll_context_route_uses_the_normalized_reader_for_a_v2_notebook(monkeypatch):
    conn = RecordingConnection([])
    reads = []
    notebook = {
        "notebook_id": "group:G123456", "notebook_type": "group",
        "owner_group_id": "G123456", "source_table_name": "legacy_group",
        "storage_version": 2,
    }
    monkeypatch.setattr(main, "_get_db_connection", lambda: conn)
    monkeypatch.setattr(main, "_current_user_id", lambda: "U1")
    monkeypatch.setattr(main, "_resolve_notebook_for_poll", lambda *_args, **_kwargs: notebook)
    monkeypatch.setattr(main, "_fetch_places_for_notebook", lambda *args: reads.append(args) or [{
        "placeId": "p1", "notebookPlaceId": "np1", "placeType": "restaurant",
        "title": "正常化餐廳", "address": "測試路 1 號", "lat": 25.0, "lng": 121.0,
        "canonicalData": {}, "userNote": "", "visitStatus": "",
    }])
    monkeypatch.setattr(main, "_list_polls_for_notebook", lambda *_args: [])
    monkeypatch.setenv("HOJA_PLACE_READ_CUTOVER_READY", "true")

    client = main.app.test_client()
    response = client.get("/api/polls/context?notebook_id=group:G123456&group_id=G123456")

    assert response.status_code == 200
    assert response.get_json()["locations"][0]["title"] == "正常化餐廳"
    assert reads == [(conn, "group:G123456", "all")]


def test_v2_reads_require_an_explicit_cutover_gate(monkeypatch):
    reads = []
    monkeypatch.delenv("HOJA_PLACE_READ_CUTOVER_READY", raising=False)
    monkeypatch.setattr(main, "_fetch_places_for_notebook", lambda *args: reads.append(args))

    with pytest.raises(main.NormalizedPlaceReadUnavailable, match="cutover_not_ready"):
        main._fetch_locations_for_notebook(object(), "U1", {"notebook_id": "personal:U1", "storage_version": 2})

    assert reads == []


@pytest.mark.parametrize("path", [
    "/get_locations?line_user_id=U1&notebook_id=personal:U1",
    "/api/polls/context?notebook_id=group:G123456&group_id=G123456",
])
def test_v2_schema_unavailable_returns_structured_503_for_location_and_poll_reads(monkeypatch, path):
    conn = RecordingConnection([])
    notebook = {
        "notebook_id": "group:G123456" if "polls" in path else "personal:U1",
        "notebook_type": "group" if "polls" in path else "personal",
        "owner_group_id": "G123456" if "polls" in path else None,
        "source_table_name": "legacy_places", "storage_version": 2,
    }
    monkeypatch.setenv("HOJA_PLACE_READ_CUTOVER_READY", "true")
    monkeypatch.setattr(main, "_current_user_id", lambda: "U1")
    monkeypatch.setattr(main, "_get_db_connection", lambda: conn)
    monkeypatch.setattr(main, "_resolve_notebook", lambda *_args: notebook)
    monkeypatch.setattr(main, "_resolve_notebook_for_poll", lambda *_args, **_kwargs: notebook)
    monkeypatch.setattr(main, "_fetch_places_for_notebook", lambda *args: (_ for _ in ()).throw(psycopg2.errors.UndefinedTable("missing")))

    response = main.app.test_client().get(path)

    assert response.status_code == 503
    assert response.get_json()["code"] == "normalized_place_schema_unavailable"
