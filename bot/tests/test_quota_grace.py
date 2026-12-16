"""Trial timestamps use isolated TEMP tables, never production user records."""
import sys
from pathlib import Path
from unittest.mock import Mock
import psycopg2
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import linet

USER='U'+'a'*32
class Borrowed:
    def __init__(self,conn):self.conn=conn
    def __getattr__(self,key):return getattr(self.conn,key)
    def close(self):pass

@pytest.fixture
def policy(monkeypatch):
    conn=psycopg2.connect(dbname='hoja',user='postgres',password='hoja',host='127.0.0.1')
    with conn.cursor() as cur:
        cur.execute('CREATE TEMP TABLE hoja_user_quota_profiles(line_user_id TEXT PRIMARY KEY,first_seen_at TIMESTAMPTZ NOT NULL)')
        cur.execute('CREATE TEMP TABLE hoja_notebooks(owner_user_id TEXT,notebook_type TEXT,created_at TIMESTAMPTZ)')
        cur.execute('CREATE TEMP TABLE hoja_user_preferences(line_user_id TEXT,created_at TIMESTAMPTZ)')
        cur.execute('CREATE TEMP TABLE hoja_message_audit_logs(actor_line_user_id TEXT,direction TEXT,created_at TIMESTAMPTZ)')
        cur.execute('CREATE TEMP TABLE hoja_daily_quota_usage(line_user_id TEXT,created_at TIMESTAMPTZ)')
    conn.commit()
    monkeypatch.setattr(linet,'_get_db_connection',lambda:Borrowed(conn))
    monkeypatch.setattr(linet,'_get_global_config_int',lambda *a:5)
    manager=Mock()
    manager.get_hoja_level.return_value=1
    monkeypatch.setattr(linet,'HugginManager',lambda:manager)
    yield conn,manager
    conn.close()

@pytest.mark.parametrize('age,limited',[('0 hours',False),('47 hours 59 minutes',False),('48 hours',True),('49 hours',True)])
def test_new_user_gets_a_full_48_hours(policy,age,limited):
    conn,manager=policy
    with conn.cursor() as cur:
        cur.execute("INSERT INTO hoja_notebooks VALUES (%s,'personal',NOW()-%s::interval)",(USER,age))
    conn.commit()
    assert linet._is_daily_quota_limited_user(USER) is limited
    if not limited:manager.get_hoja_level.assert_not_called()


def test_earliest_history_prevents_old_users_getting_a_new_trial(policy):
    conn,_=policy
    with conn.cursor() as cur:
        cur.execute("INSERT INTO hoja_notebooks VALUES (%s,'personal',NOW())",(USER,))
        cur.execute("INSERT INTO hoja_user_preferences VALUES (%s,NOW()-INTERVAL '10 days')",(USER,))
    conn.commit()
    assert linet._is_daily_quota_limited_user(USER)
    with conn.cursor() as cur:
        cur.execute('SELECT first_seen_at < NOW()-INTERVAL \'9 days\' FROM hoja_user_quota_profiles WHERE line_user_id=%s',(USER,))
        assert cur.fetchone()==(True,)


def test_group_only_user_uses_their_earliest_inbound_event(policy):
    conn,_=policy
    with conn.cursor() as cur:
        cur.execute("INSERT INTO hoja_message_audit_logs VALUES (%s,'inbound',NOW()-INTERVAL '47 hours')",(USER,))
    conn.commit()
    assert not linet._is_daily_quota_limited_user(USER)


def test_first_seen_is_persistent_and_old_high_level_users_stay_unlimited(policy):
    conn,manager=policy
    assert not linet._is_daily_quota_limited_user(USER)
    with conn.cursor() as cur:
        cur.execute("UPDATE hoja_user_quota_profiles SET first_seen_at=NOW()-INTERVAL '3 days'")
    conn.commit()
    assert linet._is_daily_quota_limited_user(USER)
    manager.get_hoja_level.return_value=5
    assert not linet._is_daily_quota_limited_user(USER)


@pytest.mark.parametrize('usage_type',[linet.DAILY_QUOTA_USAGE_TEXT,linet.DAILY_QUOTA_USAGE_LINK])
def test_grace_bypasses_all_daily_counters(policy,monkeypatch,usage_type):
    counter=Mock(side_effect=AssertionError('grace users must not consult a daily cap'))
    monkeypatch.setattr(linet,'_has_daily_quota_remaining',counter)
    charge=Mock(side_effect=AssertionError('grace users must not be charged'))
    monkeypatch.setattr(linet,'_increment_daily_quota_usage',charge)
    assert not linet._should_block_for_daily_quota(USER,usage_type)
    assert linet._reserve_daily_link_quota(USER)==(True,False)
    counter.assert_not_called()
    charge.assert_not_called()
