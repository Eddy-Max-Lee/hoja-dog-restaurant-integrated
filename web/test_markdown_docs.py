import hashlib
import hmac
import json
import time

import main


def test_private_markdown_doc_requires_live_group_membership(monkeypatch):
    doc = {"owner_user_id": "Uowner", "group_id": "Cgroup123", "visibility": "group"}
    monkeypatch.setattr(main, "_is_markdown_doc_group_member", lambda _group, user: user in {"Umember", "Uowner"})

    assert main._markdown_doc_access(doc, "Uoutsider") == (False, False)
    assert main._markdown_doc_access(doc, "Umember") == (True, False)
    assert main._markdown_doc_access(doc, "Uowner") == (True, True)


def test_public_markdown_doc_is_readable_without_login_but_only_owner_can_edit():
    doc = {"owner_user_id": "Uowner", "group_id": "Cgroup123", "visibility": "public"}

    assert main._markdown_doc_access(doc, "") == (True, False)
    assert main._markdown_doc_access(doc, "Ureader") == (True, False)
    assert main._markdown_doc_access(doc, "Uowner") == (True, True)


def test_internal_document_api_rejects_invalid_signature_before_database_access(monkeypatch):
    monkeypatch.setenv("HOJA_DOC_API_SECRET", "test-secret")
    client = main.app.test_client()
    response = client.post(
        "/api/docs/internal",
        data=json.dumps({"markdown": "# title"}),
        content_type="application/json",
        headers={"X-Hoja-Timestamp": str(int(time.time())), "X-Hoja-Signature": "invalid"},
    )

    assert response.status_code == 401


def test_internal_document_api_authenticates_then_validates_payload(monkeypatch):
    secret = "test-secret"
    body = json.dumps({"markdown": "", "group_id": "Cgroup123", "actor_user_id": "Uauthor", "event_id": "event-1"}, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    monkeypatch.setenv("HOJA_DOC_API_SECRET", secret)
    response = main.app.test_client().post(
        "/api/docs/internal",
        data=body,
        content_type="application/json",
        headers={"X-Hoja-Timestamp": timestamp, "X-Hoja-Signature": signature},
    )

    assert response.status_code == 400


def test_document_editor_uses_publicly_routed_api(monkeypatch):
    class Connection:
        def close(self):
            pass

    monkeypatch.setattr(main, "_get_db_connection", Connection)
    monkeypatch.setattr(main, "_get_markdown_doc", lambda _conn, _id: {
        "doc_id": "document1234567890",
        "group_id": "Cgroup123",
        "owner_user_id": "Uowner",
        "markdown": "# Example",
        "visibility": "public",
        "revision": 1,
    })
    monkeypatch.setattr(main, "_markdown_doc_access", lambda _doc, _user: (True, False))
    client = main.app.test_client()

    page = client.get("/u/docs/document1234567890")
    api = client.get("/u/api/docs/document1234567890")

    assert page.status_code == 200
    assert b"/u/api/docs/" in page.data
    assert api.status_code == 200
    assert api.get_json()["markdown"] == "# Example"
