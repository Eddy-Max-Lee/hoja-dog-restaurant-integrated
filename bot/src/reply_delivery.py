"""Opt-in delivery for single URL jobs. Reply tokens exist only in memory."""
import json
import os
import time


def enabled_for(source_type, user_id):
    if os.getenv('HOJA_URL_REPLY_ENABLED', '0') != '1' or source_type != 'user':
        return False
    allowed = {item.strip() for item in os.getenv('HOJA_URL_REPLY_USERS', '').split(',') if item.strip()}
    return not allowed or user_id in allowed


def reply_window():
    try:
        return max(1, min(45, float(os.getenv('HOJA_URL_REPLY_WINDOW_SECONDS', '40'))))
    except ValueError:
        return 40


def claim_event(connection_factory, event_id):
    """Persist a claim across workers and webhook redeliveries, before parsing."""
    conn = connection_factory()
    try:
        with conn.cursor() as cur:
            cur.execute('''CREATE TABLE IF NOT EXISTS hoja_url_delivery (
                event_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())''')
            cur.execute('''INSERT INTO hoja_url_delivery(event_id, status)
                VALUES (%s, 'processing') ON CONFLICT DO NOTHING RETURNING event_id''', (event_id,))
            claimed = cur.fetchone() is not None
        conn.commit()
        return claimed
    finally:
        conn.close()


class ReplyDelivery:
    def __init__(self, api, target, token, received_at, event_id, connection_factory):
        self.api, self.target, self.token = api, target, token
        self.received_at, self.event_id = received_at, event_id
        self.connection_factory = connection_factory
        self.attempted = False

    def record(self, status, **details):
        # Never serialize exceptions or the token into delivery logs.
        print(json.dumps(dict(event='url_delivery', event_id=self.event_id,
                              status=status, elapsed=round(time.monotonic() - self.received_at, 3),
                              **details)))
        try:
            conn = self.connection_factory()
            try:
                with conn.cursor() as cur:
                    cur.execute('''UPDATE hoja_url_delivery SET status=%s, updated_at=NOW()
                        WHERE event_id=%s''', (status, self.event_id))
                conn.commit()
            finally:
                conn.close()
        except Exception:
            print('url_delivery status persistence failed')

    def send(self, messages):
        if self.attempted:
            return
        messages = list(messages) if isinstance(messages, (list, tuple)) else [messages]
        messages = [message for message in messages if message is not None]
        if not messages:
            return
        self.attempted = True  # Includes uncertain network outcomes; never send twice.
        if len(messages) > 5:
            self.record('rejected', reason='too_many_messages')
            return
        if self.token and time.monotonic() - self.received_at < reply_window():
            try:
                self.api.reply_message(self.token, messages, timeout=5)
            except Exception as error:
                status = getattr(error, 'status_code', None)
                body = getattr(error, 'error', None)
                invalid_token = status == 400 and getattr(body, 'message', '') == 'Invalid reply token'
                if not invalid_token:
                    self.token = ''
                    self.record('reply_rejected' if status == 400 else 'reply_uncertain', http_status=status)
                    return
                self.record('reply_token_invalid')
            else:
                self.token = ''
                self.record('reply_succeeded')
                return
        try:
            self.api.push_message(self.target, messages, timeout=5)
        except Exception as error:
            self.record('push_failed', http_status=getattr(error, 'status_code', None))
        else:
            self.record('push_succeeded')
        finally:
            self.token = ''
