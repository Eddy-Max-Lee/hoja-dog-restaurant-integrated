import sys


sys.path.append("/code/hoja_dog_integrated/bot/src")

import linet


def _raise_database_unavailable():
    raise linet.psycopg2.OperationalError("database unavailable")


def test_pending_notebook_lookup_fails_open_when_database_is_unavailable(monkeypatch):
    monkeypatch.setattr(linet, "_get_db_connection", _raise_database_unavailable)

    assert linet._get_pending_notebook_state("user:test") is None


def test_event_logging_does_not_interrupt_requests_when_database_is_unavailable(monkeypatch):
    monkeypatch.setattr(linet, "_get_db_connection", _raise_database_unavailable)

    linet._log_hoja_event(event_type="shared_link_received", source_url="https://example.com")
