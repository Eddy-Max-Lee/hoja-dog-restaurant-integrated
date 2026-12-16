from unittest.mock import Mock

import pytest

import web.main as main
from hoja_place_core.models import DuplicateScope, ImportResult, PlaceType


class FakeConnection:
    def __init__(self):
        self.closed = False
        self.commits = 0
        self.rollbacks = 0

    def close(self):
        self.closed = True

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class TrackingBatchService:
    """A batch-shaped stand-in that finalizes on the same fake connection."""

    def __init__(self, connection, result):
        self.connection = connection
        self.result = result
        self.batch_calls = 0
        self.requests = []

    def batch(self):
        self.batch_calls += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, _exc_value, _traceback):
        if exc_type is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        return False

    def import_place(self, request):
        self.requests.append(request)
        return self.result


def _result(scope):
    return ImportResult(
        place_id="p1",
        notebook_id="personal:U1",
        place_type=PlaceType.RESTAURANT,
        duplicate_scope=scope,
        source_status="linked",
        api_calls_made=0,
        fields_updated=(),
    )


def _payload():
    return {
        "line_user_id": "U1",
        "notebook_id": "personal:U1",
        "title": "Test Cafe",
        "address": "Taipei Test Road 1",
        "lat": "25.03",
        "lng": "121.56",
        "rating": "4.5",
        "ratingCount": "24",
        "placeId": "google-place-1",
        "googleUrl": "https://www.google.com/maps/search/?api=1&query=Test+Cafe&query_place_id=google-place-1",
    }


def _post_with_result(monkeypatch, result):
    conn = FakeConnection()
    service = TrackingBatchService(conn, result)
    monkeypatch.setattr(main, "_current_user_id", lambda: "U1")
    monkeypatch.setattr(main, "_get_db_connection", lambda: conn)
    monkeypatch.setattr(
        main,
        "_resolve_notebook",
        lambda *_args: {"notebook_id": "personal:U1", "source_table_name": "legacy_places"},
    )
    monkeypatch.setattr(main, "_place_import_service", lambda actual_conn: service)
    return main.app.test_client(), conn, service


def test_storage_v1_google_import_dual_writes_so_the_legacy_reader_never_hides_new_places(monkeypatch):
    client, conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.GLOBAL_SOURCE))
    queue = Mock()
    legacy_write = Mock()
    monkeypatch.setattr(main, "_queue_google_enrichment", queue)
    monkeypatch.setattr(main, "_legacy_insert_google_location", legacy_write)

    response = client.post("/u/add_google_location", json=_payload())

    assert response.status_code == 200
    assert response.get_json() == {
        "ok": True,
        "placeId": "p1",
        "duplicateScope": "global_source",
        "apiCallsMade": 0,
    }
    request = service.requests[0]
    assert request.notebook_id == "personal:U1"
    assert request.actor_user_id == "U1"
    assert request.source_url == _payload()["googleUrl"]
    assert request.candidate.display_name == "Test Cafe"
    assert request.candidate.address == "Taipei Test Road 1"
    assert request.candidate.latitude == 25.03
    assert request.candidate.longitude == 121.56
    assert request.candidate.provider == "google_maps"
    assert request.candidate.provider_place_id == "google-place-1"
    assert request.candidate.google_maps_url == _payload()["googleUrl"]
    assert request.candidate.fields == {"rating": "4.5", "userRatingCount": "24"}
    queue.assert_not_called()
    legacy_write.assert_called_once()
    assert conn.closed is True


def test_storage_v1_duplicate_import_still_mirrors_the_legacy_reader_without_enrichment(monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NOTEBOOK_PLACE))
    queue = Mock()
    legacy_write = Mock()
    monkeypatch.setattr(main, "_queue_google_enrichment", queue)
    monkeypatch.setattr(main, "_legacy_insert_google_location", legacy_write)

    response = client.post("/u/add_google_location", json=_payload())

    assert response.status_code == 200
    assert response.get_json()["duplicateScope"] == "notebook_place"
    assert len(service.requests) == 1
    queue.assert_not_called()
    legacy_write.assert_called_once()


def test_storage_v2_import_is_rejected_until_the_explicit_read_cutover_is_ready(monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    legacy_write = Mock()
    monkeypatch.setattr(
        main,
        "_resolve_notebook",
        lambda *_args: {
            "notebook_id": "personal:U1", "source_table_name": "legacy_places", "storage_version": 2,
        },
    )
    monkeypatch.setattr(main, "_legacy_insert_google_location", legacy_write)
    monkeypatch.delenv("HOJA_PLACE_READ_CUTOVER_READY", raising=False)

    response = client.post("/u/add_google_location", json=_payload())

    assert response.status_code == 503
    assert response.get_json()["code"] == "normalized_place_cutover_not_ready"
    assert service.requests == []
    legacy_write.assert_not_called()


@pytest.mark.parametrize(
    "scope",
    [
        DuplicateScope.NOTEBOOK_SOURCE,
        DuplicateScope.NOTEBOOK_PLACE,
        DuplicateScope.GLOBAL_SOURCE,
        DuplicateScope.GLOBAL_PLACE,
    ],
)
def test_dual_write_skips_legacy_enrichment_for_existing_place(monkeypatch, scope):
    client, _conn, _service = _post_with_result(monkeypatch, _result(scope))
    legacy_write = Mock()
    queue = Mock()
    monkeypatch.setenv("HOJA_PLACE_DUAL_WRITE", "true")
    monkeypatch.setattr(main, "_legacy_insert_google_location", legacy_write)
    monkeypatch.setattr(main, "_queue_google_enrichment", queue)

    response = client.post("/u/add_google_location", json=_payload())

    assert response.status_code == 200
    legacy_write.assert_called_once()
    queue.assert_not_called()


def test_dual_write_allows_legacy_enrichment_for_new_place(monkeypatch):
    client, _conn, _service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    legacy_write = Mock()
    queue = Mock()
    monkeypatch.setenv("HOJA_PLACE_DUAL_WRITE", "true")
    monkeypatch.setattr(main, "_legacy_insert_google_location", legacy_write)
    monkeypatch.setattr(main, "_queue_google_enrichment", queue)

    response = client.post("/u/add_google_location", json=_payload())

    assert response.status_code == 200
    legacy_write.assert_called_once()
    queue.assert_called_once()


def test_dual_write_uses_one_batch_commit_before_queuing_new_place(monkeypatch):
    conn = FakeConnection()
    service = TrackingBatchService(conn, _result(DuplicateScope.NONE))
    legacy_write = Mock()
    queue = Mock()
    monkeypatch.setenv("HOJA_PLACE_DUAL_WRITE", "true")
    monkeypatch.setattr(main, "_current_user_id", lambda: "U1")
    monkeypatch.setattr(main, "_get_db_connection", lambda: conn)
    monkeypatch.setattr(main, "_resolve_notebook", lambda *_args: {"notebook_id": "personal:U1", "source_table_name": "legacy_places"})
    monkeypatch.setattr(main, "_place_import_service", lambda actual_conn: service)
    monkeypatch.setattr(main, "_legacy_insert_google_location", legacy_write)
    monkeypatch.setattr(main, "_queue_google_enrichment", queue)

    response = main.app.test_client().post("/u/add_google_location", json=_payload())

    assert response.status_code == 200
    assert service.connection is conn
    assert service.batch_calls == 1
    assert conn.commits == 1
    assert conn.rollbacks == 0
    legacy_write.assert_called_once()
    queue.assert_called_once()


def test_dual_write_legacy_failure_rolls_back_without_enrichment(monkeypatch):
    conn = FakeConnection()
    service = TrackingBatchService(conn, _result(DuplicateScope.NONE))
    queue = Mock()
    monkeypatch.setenv("HOJA_PLACE_DUAL_WRITE", "true")
    monkeypatch.setattr(main, "_current_user_id", lambda: "U1")
    monkeypatch.setattr(main, "_get_db_connection", lambda: conn)
    monkeypatch.setattr(main, "_resolve_notebook", lambda *_args: {"notebook_id": "personal:U1", "source_table_name": "legacy_places"})
    monkeypatch.setattr(main, "_place_import_service", lambda actual_conn: service)
    monkeypatch.setattr(main, "_legacy_insert_google_location", Mock(side_effect=RuntimeError("legacy failed")))
    monkeypatch.setattr(main, "_queue_google_enrichment", queue)

    response = main.app.test_client().post("/u/add_google_location", json=_payload())

    assert response.status_code == 500
    assert conn.commits == 0
    assert conn.rollbacks == 1
    queue.assert_not_called()


def test_missing_google_url_uses_distinct_canonical_urls_for_distinct_place_ids(monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    monkeypatch.setattr(main, "_legacy_insert_google_location", Mock())
    monkeypatch.setattr(main, "_queue_google_enrichment", Mock())
    first = _payload()
    first.update({"googleUrl": "", "placeId": "google-place-one"})
    second = _payload()
    second.update({"googleUrl": "", "placeId": "google-place-two"})

    assert client.post("/u/add_google_location", json=first).status_code == 200
    assert client.post("/u/add_google_location", json=second).status_code == 200

    sources = [request.source_url for request in service.requests]
    assert sources == [
        "https://www.google.com/maps/search/?api=1&query=Test+Cafe+Taipei+Test+Road+1&query_place_id=google-place-one",
        "https://www.google.com/maps/search/?api=1&query=Test+Cafe+Taipei+Test+Road+1&query_place_id=google-place-two",
    ]


def test_missing_google_url_and_place_id_is_rejected_without_import(monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    payload = _payload()
    payload.update({"googleUrl": "", "placeId": ""})

    response = client.post("/u/add_google_location", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "googleUrl or placeId is required"}
    assert service.requests == []


@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/",
        "https://maps.google.com/notmaps",
        "https://evil.google.evil/maps/search/?query=Test",
    ],
)
def test_invalid_google_url_without_place_id_is_rejected(url):
    with pytest.raises(ValueError, match="googleUrl or placeId is required"):
        main._google_import_source_url(url, "", "Test Cafe", "Taipei Test Road 1")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/maps",
        "https://www.google.com/maps/search/?api=1",
        "https://www.google.com/maps/@25.03,121.56,12z",
    ],
)
def test_generic_google_maps_url_without_place_evidence_is_rejected(url, monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    payload = _payload()
    payload.update({"googleUrl": url, "placeId": ""})

    response = client.post("/u/add_google_location", json=payload)

    assert response.status_code == 400
    assert service.requests == []


def test_generic_google_maps_url_falls_back_to_submitted_place_id():
    source = main._google_import_source_url(
        "https://www.google.com/maps/search/?api=1",
        "google-place-1",
        "Test Cafe",
        "Taipei Test Road 1",
    )

    assert source == "https://www.google.com/maps/search/?api=1&query=Test+Cafe+Taipei+Test+Road+1&query_place_id=google-place-1"


def test_mismatched_google_url_place_id_is_rejected_without_import(monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    payload = _payload()
    payload["placeId"] = "submitted-place-id"
    payload["googleUrl"] = "https://www.google.com/maps/search/?api=1&query=Test+Cafe&query_place_id=url-place-id"

    response = client.post("/u/add_google_location", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "googleUrl query_place_id does not match placeId"}
    assert service.requests == []


class LegacyStorageCursor:
    def __init__(self, connection):
        self.connection = connection
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        text = str(query)
        if "pg_advisory_xact_lock" in text:
            self.connection.locks.append(params[0])
        elif "SELECT 1 FROM" in text:
            self._row = (1,) if params[0] in self.connection.rows else None
        elif "INSERT INTO" in text:
            self.connection.rows[params[0]] = {"provider": tuple(params), "manual": {}}
            self.connection.inserts += 1
        elif "UPDATE" in text:
            self.connection.rows[params[-1]]["provider"] = tuple(params)
            self.connection.update_query = text
            self.connection.updates += 1

    def fetchone(self):
        return self._row

    def fetchall(self):
        return []


class LegacyStorageConnection:
    def __init__(self):
        self.rows = {}
        self.locks = []
        self.inserts = 0
        self.updates = 0
        self.update_query = ""

    def cursor(self, *args, **kwargs):
        return LegacyStorageCursor(self)


def test_legacy_dual_write_upserts_one_row_for_retries_and_duplicate_scopes(monkeypatch):
    connection = LegacyStorageConnection()
    notebook = {"notebook_id": "personal:U1", "source_table_name": "legacy_places"}
    first = main.PlaceCandidate(
        display_name="Test Cafe",
        address="Taipei Test Road 1",
        provider="google_maps",
        provider_place_id="google-place-1",
        google_maps_url="https://www.google.com/maps/search/?api=1&query=Test+Cafe",
        fields={"rating": 4.5, "userRatingCount": 24},
    )
    duplicate_source = main.PlaceCandidate(
        display_name="Test Cafe",
        address="Taipei Test Road 1",
        provider="google_maps",
        provider_place_id="google-place-1",
        google_maps_url="https://www.google.com/maps/place/Test+Cafe",
        fields={"rating": 4.6, "userRatingCount": 25},
    )
    monkeypatch.setattr(main, "_ensure_review_table_columns", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "_sync_master_tags", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "_upsert_location_tags", lambda *args, **kwargs: None)

    first_id = main._legacy_insert_google_location(connection, notebook, first, "p1")
    connection.rows[first_id]["manual"] = {
        "conclusion": "handwritten conclusion",
        "recomm_dish": "handwritten dishes",
        "contact": "handwritten contact",
    }
    retry_id = main._legacy_insert_google_location(connection, notebook, first, "p1")
    duplicate_id = main._legacy_insert_google_location(connection, notebook, duplicate_source, "p1")

    assert first_id == retry_id == duplicate_id
    assert len(connection.rows) == 1
    assert connection.inserts == 1
    assert connection.updates == 2
    assert len(connection.locks) == 3
    assert connection.rows[first_id]["manual"] == {
        "conclusion": "handwritten conclusion",
        "recomm_dish": "handwritten dishes",
        "contact": "handwritten contact",
    }
    assert "conclusion =" not in connection.update_query.lower()
    assert "recomm_dish =" not in connection.update_query.lower()
    assert "contact =" not in connection.update_query.lower()


@pytest.mark.parametrize("payload", [[], "not an object", 7])
def test_google_location_route_rejects_non_object_json(payload):
    response = main.app.test_client().post("/u/add_google_location", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "JSON object required"}


def test_google_q_place_id_url_is_accepted_as_place_specific():
    source = main._google_import_source_url(
        "https://www.google.com/maps?q=place_id:q-place-id",
        "q-place-id",
        "Test Cafe",
        "Taipei Test Road 1",
    )

    assert source == "https://www.google.com/maps?q=place_id:q-place-id"


def test_google_q_place_id_conflict_is_rejected_without_import(monkeypatch):
    client, _conn, service = _post_with_result(monkeypatch, _result(DuplicateScope.NONE))
    payload = _payload()
    payload["placeId"] = "submitted-place-id"
    payload["googleUrl"] = "https://www.google.com/maps?q=place_id:url-place-id"

    response = client.post("/u/add_google_location", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "googleUrl query_place_id does not match placeId"}
    assert service.requests == []


@pytest.mark.parametrize("script_name", ["start-web-server.sh", "start-web-server-dev.sh"])
def test_web_start_scripts_configure_shared_core_and_dual_write(script_name):
    contents = (main.os.path.join(main.os.path.dirname(__file__), script_name))
    with open(contents, encoding="utf-8") as script:
        body = script.read()

    assert "RECORDER_SRC_DIR" in body
    assert "HOJA_PLACE_DUAL_WRITE:=true" in body
