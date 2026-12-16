"""Security regressions use TEMP tables; never read or modify user notebooks."""
import sys
from pathlib import Path
from unittest.mock import Mock

import psycopg2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main as web


class BorrowedConnection:
    def __init__(self, connection):
        self.connection = connection
    def __getattr__(self, key):
        return getattr(self.connection, key)
    def close(self):
        pass


@pytest.fixture
def db(monkeypatch):
    conn = psycopg2.connect(dbname="hoja", user="postgres", password="hoja", host="127.0.0.1")
    with conn.cursor() as c:
        c.execute("CREATE TEMP TABLE hoja_notebooks (notebook_id TEXT PRIMARY KEY, notebook_name TEXT, notebook_type TEXT, owner_user_id TEXT, owner_group_id TEXT, source_table_name TEXT, storage_version INT DEFAULT 1, created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now())")
        c.execute("CREATE TEMP TABLE hoja_notebook_members (id BIGSERIAL, notebook_id TEXT, line_user_id TEXT, created_at TIMESTAMPTZ DEFAULT now(), UNIQUE(notebook_id,line_user_id))")
        c.execute("CREATE TEMP TABLE hoja_notebook_hidden (id BIGSERIAL, notebook_id TEXT, line_user_id TEXT, UNIQUE(notebook_id,line_user_id))")
        c.execute("CREATE TEMP TABLE hoja_current_notebooks (owner_key TEXT PRIMARY KEY, notebook_id TEXT, updated_at TIMESTAMPTZ DEFAULT now())")
        c.execute("INSERT INTO hoja_notebooks VALUES ('personal:alice','Alice private','personal','alice',NULL,'alice',1), ('personal:bob','Bob private','personal','bob',NULL,'bob',1), ('group:shared','Secret collab','group',NULL,'share:secret','shared',1), ('group:empty','Empty secret','group',NULL,'Cempty','empty',1)")
        c.execute("INSERT INTO hoja_notebook_members(notebook_id,line_user_id) VALUES ('group:shared','alice')")
    conn.commit()
    for name in ('_upsert_personal_notebook','_ensure_notebook_registry_table','_ensure_notebook_members_table','_ensure_notebook_hidden_table','_ensure_current_notebook_table'):
        monkeypatch.setattr(web, name, lambda *a, **k: None)
    monkeypatch.setattr(web, '_get_db_connection', lambda: BorrowedConnection(conn))
    yield conn
    conn.close()


def test_empty_member_list_is_private(db):
    assert web._resolve_notebook(db, 'bob', 'group:empty') is None


def test_unknown_group_does_not_create_registry_entry(db):
    assert web._resolve_notebook(db, 'bob', 'group:unknown') is None
    with db.cursor() as c:
        c.execute("SELECT count(*) FROM hoja_notebooks WHERE notebook_id='group:unknown'")
        assert c.fetchone()[0] == 0


def test_invalid_explicit_notebook_does_not_fallback(db):
    assert web._resolve_notebook(db, 'bob', 'bad-id') is None


def test_nonmember_cannot_enroll_by_poll_group_id(db):
    assert web._resolve_notebook_for_poll(db, 'bob', 'group:shared', 'share:secret') is None
    with db.cursor() as c:
        c.execute("SELECT count(*) FROM hoja_notebook_members WHERE line_user_id='bob'")
        assert c.fetchone()[0] == 0


def test_web_list_contains_only_owned_or_joined_notebooks(db, monkeypatch):
    monkeypatch.setattr(web, '_current_user_id', lambda: 'bob')
    with web.app.test_client() as client:
        response = client.get('/notebooks')
    assert response.status_code == 200
    assert [n['notebook_id'] for n in response.json['notebooks']] == ['personal:bob']


def test_member_can_read_but_hidden_notebook_is_excluded(db):
    assert web._resolve_notebook(db, 'alice', 'group:shared')['notebook_name'] == 'Secret collab'
    with db.cursor() as c:
        c.execute("INSERT INTO hoja_notebook_hidden(notebook_id,line_user_id) VALUES ('group:shared','alice')")
    assert web._resolve_notebook(db, 'alice', 'group:shared') is None


def test_foreign_personal_notebook_denied(db):
    assert web._resolve_notebook(db, 'bob', 'personal:alice') is None


def recorder(db, monkeypatch):
    import linet
    monkeypatch.setattr(linet, '_get_db_connection', lambda: BorrowedConnection(db))
    for name in ('_upsert_personal_notebook', '_ensure_notebook_registry_table', '_ensure_notebook_members_table', '_ensure_current_notebook_table', '_ensure_notebook_table_exists'):
        monkeypatch.setattr(linet, name, lambda *a, **k: None)
    return linet


def test_bot_list_excludes_other_collaborations(db, monkeypatch):
    bot = recorder(db, monkeypatch)
    assert [n['notebook_id'] for n in bot._list_selectable_notebooks('user', 'bob')] == ['personal:bob']


def test_bot_current_notebook_rejects_stale_unauthorized_selection(db, monkeypatch):
    bot = recorder(db, monkeypatch)
    with db.cursor() as c:
        c.execute("INSERT INTO hoja_current_notebooks(owner_key,notebook_id) VALUES ('user:bob','group:shared')")
    with pytest.raises(PermissionError):
        bot._get_current_notebook_id('user', 'bob')


def test_bot_write_table_rejects_stale_unauthorized_selection(db, monkeypatch):
    bot = recorder(db, monkeypatch)
    with db.cursor() as c:
        c.execute("INSERT INTO hoja_current_notebooks(owner_key,notebook_id) VALUES ('user:bob','group:shared')")
    with pytest.raises(PermissionError):
        bot._resolve_storage_table_for_write('bob')


def test_draw_cannot_read_foreign_notebook(db, monkeypatch):
    import tanchigou_draw as draw
    monkeypatch.setattr(draw, '_get_db_connection', lambda: BorrowedConnection(db))
    with pytest.raises(PermissionError):
        draw._resolve_draw_table_name('bob','group:shared')


def test_group_switch_requires_verified_group_membership(db, monkeypatch):
    monkeypatch.setattr(web, '_verified_group_api', Mock(side_effect=PermissionError('denied')))
    with pytest.raises(PermissionError):
        web._switch_notebook_for_chat_context(db, current_user_id='bob', notebook={'notebook_id':'personal:bob','notebook_type':'personal','owner_user_id':'bob'},chat_context='group',chat_group_id='C'+'1'*32,keep_personal_backup=True)


def test_group_events_grant_only_current_notebook_and_known_members(db):
    from notebook_access import install_schema, sync_group_notebook, observe_group_member
    # Shadow all new schema tables as well, including when already deployed.
    with db.cursor() as c:
        c.execute('CREATE TEMP TABLE hoja_verified_group_members (group_id TEXT,line_user_id TEXT,active BOOLEAN,verified_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(group_id,line_user_id))')
        c.execute('CREATE TEMP TABLE hoja_notebook_access_audit (id BIGSERIAL,notebook_id TEXT,line_user_id TEXT,reason TEXT,group_id TEXT,created_at TIMESTAMPTZ DEFAULT now())')
        c.execute("UPDATE hoja_notebooks SET owner_group_id=%s WHERE notebook_id='group:empty'", ('C'+'1'*32,))
    api=Mock()
    api.get_group_member_ids.side_effect=RuntimeError('roster unavailable')
    api.get_group_member_profile.side_effect=lambda g,u,**kw: Mock(user_id=u) if u=='bob' else (_ for _ in ()).throw(RuntimeError('not member'))
    observe_group_member(db,'C'+'1'*32,'bob')
    observe_group_member(db,'C'+'1'*32,'outsider')
    assert sync_group_notebook(db,api,'C'+'1'*32,'group:empty','group_notebook_set') == 1
    assert web._resolve_notebook(db,'bob','group:empty')
    assert web._resolve_notebook(db,'outsider','group:empty') is None
    assert web._resolve_notebook(db,'bob','group:shared') is None
    with db.cursor() as c:
        c.execute('SELECT reason FROM hoja_notebook_access_audit')
        assert c.fetchall()==[('group_notebook_set',)]


@pytest.fixture
def group_tables(db):
    with db.cursor() as c:
        c.execute('CREATE TEMP TABLE hoja_verified_group_members (group_id TEXT,line_user_id TEXT,active BOOLEAN,verified_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(group_id,line_user_id))')
        c.execute('CREATE TEMP TABLE hoja_notebook_access_audit (id BIGSERIAL,notebook_id TEXT,line_user_id TEXT,reason TEXT,group_id TEXT,created_at TIMESTAMPTZ DEFAULT now())')
    return db


def test_valid_share_grants_only_target_and_logs_source(group_tables, monkeypatch):
    db = group_tables
    with db.cursor() as c:
        c.execute('CREATE TEMP TABLE hoja_notebook_shares (token TEXT PRIMARY KEY,owner_user_id TEXT,source_notebook_id TEXT,mode TEXT,target_notebook_id TEXT,active BOOLEAN)')
        c.execute("INSERT INTO hoja_notebook_shares VALUES ('valid-secret','alice','personal:alice','collab','group:shared',TRUE),('disabled','alice','personal:alice','collab','group:shared',FALSE)")
    monkeypatch.setattr(web, '_ensure_notebook_shares_table', lambda c: None)
    monkeypatch.setattr(web, '_current_user_id', lambda: 'bob')
    with web.app.test_client() as client:
        assert client.get('/s/disabled').status_code == 404
        assert web._resolve_notebook(db,'bob','group:shared') is None
        assert client.get('/s/valid-secret').status_code == 302
    assert web._resolve_notebook(db,'bob','group:shared')
    assert web._resolve_notebook(db,'bob','group:empty') is None
    with db.cursor() as c:
        c.execute('SELECT reason FROM hoja_notebook_access_audit')
        assert c.fetchall() == [('share_link',)]


def test_share_cannot_enroll_in_deleted_target(group_tables, monkeypatch):
    db=group_tables
    with db.cursor() as c:
        c.execute('CREATE TEMP TABLE hoja_notebook_shares (token TEXT PRIMARY KEY,owner_user_id TEXT,source_notebook_id TEXT,mode TEXT,target_notebook_id TEXT,active BOOLEAN)')
        c.execute("INSERT INTO hoja_notebook_shares VALUES ('orphan','alice','personal:alice','collab','group:deleted',TRUE)")
    monkeypatch.setattr(web, '_ensure_notebook_shares_table', lambda c: None)
    monkeypatch.setattr(web, '_current_user_id', lambda: 'bob')
    with web.app.test_client() as client:
        assert client.get('/s/orphan').status_code == 404


def test_direct_map_rejects_unauthorized_selection(db, monkeypatch):
    monkeypatch.setattr(web, '_current_user_id', lambda: 'bob')
    monkeypatch.setattr(web, '_get_or_create_user_preferences', lambda *a: {})
    monkeypatch.setattr(web, '_google_maps_api_key', lambda: 'fake')
    with web.app.test_client() as client:
        assert client.get('/u/bob?notebook_id=group:shared').status_code == 404


def test_old_private_switch_button_never_reveals_title(db, monkeypatch):
    bot=recorder(db,monkeypatch)
    api=Mock()
    monkeypatch.setattr(bot,'LineBotApi',lambda *a: api)
    monkeypatch.setattr(bot,'AuditedLineBotApi',lambda api,ctx: api)
    monkeypatch.setattr(bot,'record_inbound_event',lambda *a: None)
    bot._handle_line_event({'type':'postback','replyToken':'reply','source':{'type':'user','userId':'bob'},'postback':{'data':'hoja_notebook|act=switch|notebook_id=group:shared'}})
    assert 'Secret collab' not in str(api.reply_message.call_args)
    with db.cursor() as c:
        c.execute("SELECT count(*) FROM hoja_current_notebooks WHERE owner_key='user:bob'")
        assert c.fetchone()[0] == 0


def test_webhook_processes_all_events_and_rejects_invalid_signature(monkeypatch):
    import hashlib, hmac, base64, json
    import linet as bot
    monkeypatch.setattr(bot,'LINE_CHANNEL_ACCESS_TOKEN','test')
    monkeypatch.setattr(bot,'LINE_CHANNEL_SECRET','secret')
    handler=Mock()
    monkeypatch.setattr(bot,'_handle_line_event',handler)
    payload=json.dumps({'events':[{'type':'join','source':{'type':'group','groupId':'C'+'1'*32}}, {'type':'memberJoined','source':{'type':'group','groupId':'C'+'1'*32},'joined':{'members':[{'type':'user','userId':'bob'}]}}]})
    signature=base64.b64encode(hmac.new(b'secret',payload.encode(),hashlib.sha256).digest()).decode()
    with bot.app.test_client() as client:
        assert client.post('/callback',data=payload,headers={'X-Line-Signature':signature}).status_code == 200
        assert handler.call_count == 2
        assert client.post('/callback',data=payload,headers={'X-Line-Signature':'forged'}).status_code == 400
        assert handler.call_count == 2


def test_member_joined_adds_only_new_users_to_current_group_notebook(group_tables,monkeypatch):
    db=group_tables
    bot=recorder(db,monkeypatch)
    gid='C'+'1'*32
    with db.cursor() as c:
        c.execute("UPDATE hoja_notebooks SET owner_group_id=%s WHERE notebook_id='group:empty'",(gid,))
    api=Mock()
    monkeypatch.setattr(bot,'LineBotApi',lambda *a: api)
    monkeypatch.setattr(bot,'AuditedLineBotApi',lambda api,ctx: api)
    monkeypatch.setattr(bot,'record_inbound_event',lambda *a: None)
    monkeypatch.setattr(bot,'_get_current_notebook_id',lambda *a,**k:'group:empty')
    monkeypatch.setattr(bot,'_upsert_group_notebook',lambda *a,**k:'g_'+gid)
    bot._handle_line_event({'type':'memberJoined','source':{'type':'group','groupId':gid},'joined':{'members':[{'type':'user','userId':'bob'}]}})
    assert web._resolve_notebook(db,'bob','group:empty')
    assert web._resolve_notebook(db,'bob','group:shared') is None
    api.get_group_member_ids.assert_not_called()


def test_group_notebook_set_enumerates_all_pages_and_records_grants(group_tables):
    from notebook_access import sync_group_notebook
    db=group_tables
    gid='C'+'1'*32
    with db.cursor() as c:
        c.execute("UPDATE hoja_notebooks SET owner_group_id=%s WHERE notebook_id='group:empty'",(gid,))
    api=Mock()
    api.get_group_member_ids.side_effect=[Mock(member_ids=['alice'],next='page2'),Mock(member_ids=['bob'],next=None)]
    assert sync_group_notebook(db,api,gid,'group:empty','group_notebook_set')==2
    assert web._resolve_notebook(db,'bob','group:empty')
    assert api.get_group_member_ids.call_args_list[1].kwargs == {'start':'page2', 'timeout':5}


@pytest.mark.parametrize('path', ['/get_locations','/u/search_tags','/notebooks/export_csv', '/notebooks/export_csv_portal','/notebooks/export_csv_to_sheets','/api/polls/context'])
def test_foreign_notebook_get_endpoints_deny(db,monkeypatch,path):
    monkeypatch.setattr(web,'_current_user_id',lambda:'bob')
    with web.app.test_client() as client:
        response=client.get(path,query_string={'line_user_id':'bob','notebook_id':'group:shared','group_id':'share:secret'})
    assert response.status_code==404
    assert b'Secret collab' not in response.data


@pytest.mark.parametrize('path', ['/notebooks/rename','/notebooks/duplicate','/notebooks/delete','/notebooks/switch_current','/notebooks/create_share_link','/notebooks/export_google_maps','/notebooks/export_to_sheets','/locations/downrank','/delete_location','/mark_as_eaten','/toggle_vote','/copy_to_notebook','/api/polls'])
def test_foreign_notebook_mutation_endpoints_deny(db,monkeypatch,path):
    monkeypatch.setattr(web,'_current_user_id',lambda:'bob')
    with web.app.test_client() as client:
        response=client.post(path,json={'line_user_id':'bob','notebook_id':'group:shared','source_notebook_id':'group:shared','target_notebook_id':'personal:bob','title':'Example','address':'Example street','notebook_name':'Example','new_name':'Example','rating':3,'mode':'collab'})
    assert response.status_code==404


def test_async_import_denies_before_import_or_legacy_write(db,monkeypatch):
    bot=recorder(db,monkeypatch)
    service=Mock(side_effect=AssertionError('unauthorized import'))
    monkeypatch.setattr(bot,'create_place_import_service',service)
    monkeypatch.setattr(bot,'_log_hoja_event',lambda **kw:None)
    with pytest.raises(PermissionError):
        bot.handle_database_operations('bob',{},log_context={'actor_line_user_id':'bob','notebook_id':'group:shared','chat_type':'user'})
    service.assert_not_called()


def test_group_context_cannot_reuse_membership_of_another_notebook(db):
    from notebook_access import require_access
    with pytest.raises(PermissionError):
        require_access(db,'alice','group:shared',trusted_group_id='C'+'1'*32)


def test_revoked_member_cannot_use_previously_signed_export(db,monkeypatch):
    import time
    monkeypatch.setattr(web,'_current_user_id',lambda:'bob')
    token=web._build_csv_export_token({'line_user_id':'alice','notebook_id':'group:shared','exp':int(time.time())+60})
    with db.cursor() as c:
        c.execute("DELETE FROM hoja_notebook_members WHERE notebook_id='group:shared'")
    with web.app.test_client() as client:
        assert client.get('/notebooks/export_csv_signed',query_string={'token':token}).status_code==404


def test_text_confirmation_sid_from_another_chat_cannot_impersonate_saved_actor(db,monkeypatch):
    bot=recorder(db,monkeypatch)
    api=Mock()
    monkeypatch.setattr(bot,'LineBotApi',lambda *a:api)
    monkeypatch.setattr(bot,'AuditedLineBotApi',lambda api,ctx:api)
    monkeypatch.setattr(bot,'record_inbound_event',lambda *a:None)
    monkeypatch.setattr(bot,'_get_pending_text_state',lambda sid:{'user_id':'alice','row':{'店家名稱':'Private place'},'log_context':{'actor_line_user_id':'alice','chat_type':'user','notebook_id':'group:shared'}})
    imported=Mock()
    monkeypatch.setattr(bot,'handle_database_operations',imported)
    class Thread:
        def __init__(self,target=None,args=(),**kw): self.target,self.args=target,args
        def start(self): self.target(*self.args)
    monkeypatch.setattr(bot.threading,'Thread',Thread)
    monkeypatch.setattr(bot,'_delete_pending_text_state',lambda sid:None)
    bot._handle_line_event({'type':'postback','replyToken':'reply','source':{'type':'user','userId':'bob'},'postback':{'data':'tg_text|sid=another-chat|act=confirm'}})
    imported.assert_not_called()
    assert 'Private place' not in str(api.reply_message.call_args)


def test_roster_fallback_revalidates_members_known_from_existing_group_notebooks(group_tables):
    from notebook_access import sync_group_notebook
    db=group_tables
    gid='C'+'1'*32
    with db.cursor() as c:
        c.execute("UPDATE hoja_notebooks SET owner_group_id=%s WHERE notebook_type='group'",(gid,))
    api=Mock()
    api.get_group_member_ids.side_effect=RuntimeError('roster unavailable')
    api.get_group_member_profile.side_effect=lambda g,u,**kw:Mock(user_id=u)
    assert sync_group_notebook(db,api,gid,'group:empty','group_notebook_set')==1
    assert web._resolve_notebook(db,'alice','group:empty')


def test_departed_known_members_are_not_reenrolled_by_roster_fallback(group_tables):
    from notebook_access import sync_group_notebook,observe_group_member
    db=group_tables
    gid='C'+'1'*32
    with db.cursor() as c:
        c.execute("UPDATE hoja_notebooks SET owner_group_id=%s WHERE notebook_type='group'",(gid,))
    observe_group_member(db,gid,'alice',active=False)
    api=Mock()
    api.get_group_member_ids.side_effect=RuntimeError('roster unavailable')
    assert sync_group_notebook(db,api,gid,'group:empty','group_notebook_set')==0
    api.get_group_member_profile.assert_not_called()
    assert web._resolve_notebook(db,'alice','group:empty') is None
