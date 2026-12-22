import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import reply_delivery as delivery_module
from reply_delivery import ReplyDelivery, claim_event, enabled_for


@pytest.fixture
def delivery(monkeypatch):
    monkeypatch.setattr(delivery_module.time, 'monotonic', lambda: 100)
    api = Mock()
    result = ReplyDelivery(api, 'user', 'secret-token', 90, 'event', Mock())
    result.record = Mock()
    return result


def line_error(status, message):
    error = RuntimeError('api error')
    error.status_code = status
    error.error = SimpleNamespace(message=message)
    return error


def test_fast_result_replies_once(delivery):
    cards = [object(), object()]
    delivery.send(cards)
    delivery.send(cards)
    delivery.api.reply_message.assert_called_once_with('secret-token', cards, timeout=5)
    delivery.api.push_message.assert_not_called()
    assert delivery.token == ''


@pytest.mark.parametrize('age', [40, 70])
def test_slow_result_pushes(delivery, age):
    delivery.received_at = 100 - age
    delivery.send('card')
    delivery.api.reply_message.assert_not_called()
    delivery.api.push_message.assert_called_once_with('user', ['card'], timeout=5)


def test_invalid_token_falls_back_to_push(delivery):
    delivery.api.reply_message.side_effect = line_error(400, 'Invalid reply token')
    delivery.send('card')
    delivery.api.push_message.assert_called_once()


@pytest.mark.parametrize('error', [TimeoutError(), line_error(500, 'Internal error'),
                                 line_error(400, 'Invalid message')])
def test_other_reply_failures_do_not_duplicate(delivery, error):
    delivery.api.reply_message.side_effect = error
    delivery.send('card')
    delivery.send('error notification')
    delivery.api.reply_message.assert_called_once()
    delivery.api.push_message.assert_not_called()


def test_push_failure_is_not_retried(delivery):
    delivery.received_at = 0
    delivery.api.push_message.side_effect = TimeoutError()
    delivery.send('card')
    delivery.send('error')
    delivery.api.push_message.assert_called_once()
    delivery.record.assert_called_once_with('push_failed', http_status=None)


def test_switch_and_allowlist(monkeypatch):
    monkeypatch.delenv('HOJA_URL_REPLY_ENABLED', raising=False)
    assert not enabled_for('user', 'U1')
    monkeypatch.setenv('HOJA_URL_REPLY_ENABLED', '1')
    monkeypatch.setenv('HOJA_URL_REPLY_USERS', 'U1,U2')
    assert enabled_for('user', 'U1')
    assert not enabled_for('user', 'U3')
    assert not enabled_for('group', 'U1')


def test_status_logs_never_contain_token(capsys):
    factory = Mock(side_effect=RuntimeError('database unavailable'))
    item = ReplyDelivery(Mock(), 'user', 'secret-token', 0, 'event', factory)
    item.record('reply_uncertain')
    assert 'secret-token' not in capsys.readouterr().out


def test_persistent_claim_is_atomic():
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [('event',), None]
    assert claim_event(lambda: conn, 'event')
    assert not claim_event(lambda: conn, 'event')
    assert 'ON CONFLICT DO NOTHING RETURNING' in cursor.execute.call_args.args[0]


def test_webhook_claims_before_dispatch(monkeypatch):
    import linet
    monkeypatch.setenv('HOJA_URL_REPLY_ENABLED', '1')
    monkeypatch.setenv('HOJA_URL_REPLY_USERS', 'U1')
    monkeypatch.setenv('HOJA_URL_LOADING_ENABLED', '0')
    monkeypatch.setattr(linet, 'LineBotApi', lambda _: Mock())
    monkeypatch.setattr(linet, 'record_inbound_event', Mock())
    monkeypatch.setattr(linet, '_should_block_for_daily_quota', lambda *_: False)
    monkeypatch.setattr(linet, 'claim_event', Mock(side_effect=[True, False]))
    monkeypatch.setattr(ReplyDelivery, 'record', Mock())
    dispatch = Mock()
    monkeypatch.setattr(linet, '_dispatch_url_message_async', dispatch)
    event = {'webhookEventId': 'e1', 'type': 'message', 'replyToken': 'secret-token',
             'source': {'type': 'user', 'userId': 'U1'},
             'message': {'id': 'm1', 'type': 'text', 'text': 'https://example.com/store'}}
    linet._handle_line_event(event)
    linet._handle_line_event(event)
    dispatch.assert_called_once()
    assert isinstance(dispatch.call_args.kwargs['delivery'], ReplyDelivery)


def test_loading_failure_is_nonfatal(monkeypatch):
    import linet
    monkeypatch.setattr(linet.requests, 'post', Mock(side_effect=TimeoutError()))
    linet._show_url_loading('U1')


def test_claim_across_real_postgres_connections():
    import os
    import uuid
    from concurrent.futures import ThreadPoolExecutor
    if os.getenv('HOJA_TEST_POSTGRES') != '1':
        pytest.skip('Set HOJA_TEST_POSTGRES=1 for isolated database concurrency check')
    import psycopg2
    from env_loader import load_env, required_secret
    load_env()
    settings = dict(dbname=os.getenv('POSTGRES_DB', 'hoja'),
                    user=os.getenv('POSTGRES_USER', 'postgres'),
                    password=required_secret('POSTGRES_PASSWORD'),
                    host=os.getenv('POSTGRES_HOST', '127.0.0.1'),
                    port=int(os.getenv('POSTGRES_PORT', '5432')))
    schema = 'test_reply_' + uuid.uuid4().hex
    admin = psycopg2.connect(**settings)
    admin.autocommit = True
    def connect():
        return psycopg2.connect(**settings, options='-c search_path=' + schema)
    try:
        with admin.cursor() as cur:
            cur.execute('CREATE SCHEMA ' + schema)
        # Bootstrap before concurrent claims, as on a staged deployment.
        assert claim_event(connect, 'bootstrap')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim_event(connect, 'same-event'), range(2)))
        assert sorted(results) == [False, True]
        api = Mock()
        item = ReplyDelivery(api, 'user', 'secret-token', delivery_module.time.monotonic(), 'same-event', connect)
        item.send('card')
        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT status FROM hoja_url_delivery WHERE event_id=%s', ('same-event',))
                assert cur.fetchone()[0] == 'reply_succeeded'
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE')
        admin.close()
