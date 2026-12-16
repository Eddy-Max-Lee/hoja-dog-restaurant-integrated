"""Links return previews; only explicit, authorized save actions import places."""
import time
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
import linet
from linebot.models import FlexSendMessage
from hoja_place_core.models import ImportResult,PlaceType,DuplicateScope


@pytest.fixture
def preview(monkeypatch):
    store={}
    monkeypatch.setattr(linet,'MULTI_SELECT_STATE',{})
    monkeypatch.setattr(linet,'_get_multi_select_state',lambda sid:store.get(sid))
    monkeypatch.setattr(linet,'_save_multi_select_state',lambda sid,state:store.__setitem__(sid,dict(state)))
    monkeypatch.setattr(linet,'_cleanup_multi_select_state',lambda:None)
    monkeypatch.setattr(linet,'_log_hoja_event',lambda **kw:None)
    monkeypatch.setattr(linet,'_notebook_display_name',lambda nb:'測試食記')
    monkeypatch.setattr(linet,'_get_db_connection',Mock)
    monkeypatch.setattr(linet,'require_access',lambda *a,**kw:None)
    monkeypatch.setattr(linet,'_place_save_lock',lambda sid:nullcontext(),raising=False)
    row={'店家名稱':'測試店','店家地址':'台北市測試路1號','評語':'好吃','推薦餐點':'麵','primary_type':'restaurant','types':['restaurant'],'gmap_link':'https://maps.google.com/?cid=1','貼文連結':'https://www.instagram.com/reel/ABC/','地圖經度':'25','地圖緯度':'121'}
    context={'notebook_id':'personal:U1','actor_line_user_id':'U1','chat_type':'user','chat_group_id':''}
    reply={'place_data':row,'gmap_link':row['gmap_link'],'quota_success':True,'_pending_place_import':{'user_id':'U1','row':row,'log_context':context,'source_url':row['貼文連結'],'platform':'IG'}}
    monkeypatch.setattr(linet,'categorize_url',lambda *a,**kw:reply)
    imported=Mock(return_value=ImportResult('p1','personal:U1',PlaceType.RESTAURANT,DuplicateScope.NONE,'linked',0,()))
    monkeypatch.setattr(linet,'handle_database_operations',imported)
    monkeypatch.setattr(linet,'_reserve_daily_link_quota',lambda *a:(True,False))
    monkeypatch.setattr(linet,'_prefetch_parking_cache_for_reply',lambda *a:None)
    bot=Mock()
    return store,row,context,reply,imported,bot


def run_preview(bot):
    linet._run_url_message_job(bot,'U1','https://www.instagram.com/reel/ABC/','U1',quota_line_user_id='U1',source_type='user',actor_line_user_id='U1')


def test_single_link_has_save_in_card_footer_and_bottom_quick_reply_without_import(preview):
    store,row,context,reply,imported,bot=preview
    run_preview(bot)
    imported.assert_not_called()
    assert store
    message=bot.push_message.call_args_list[-1].args[1]
    assert isinstance(message,FlexSendMessage)
    payload=message.as_json_dict()
    card=payload['contents']['contents'][0] if payload['contents']['type']=='carousel' else payload['contents']
    actions=[item['action'] for item in card['footer']['contents'] if item.get('type')=='button']
    assert any(a['type']=='postback' and '收藏' in a['label'] for a in actions)
    assert any('收藏' in item['action']['label'] for item in payload['quickReply']['items'])


def test_only_explicit_save_imports_once_and_uses_captured_notebook(preview):
    store,row,context,reply,imported,bot=preview
    run_preview(bot)
    imported.assert_not_called()
    sid=next(iter(store))
    ctx={'user_id':'U1','actor_line_user_id':'U1','chat_type':'user','chat_group_id':''}
    first=linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},ctx)
    second=linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},ctx)
    assert imported.call_count==1
    assert imported.call_args.args[2]['notebook_id']=='personal:U1'
    assert '已收藏' in first[0].text
    assert '收藏過' in second[0].text


def test_preview_does_not_charge_save_quota(preview,monkeypatch):
    store,row,context,reply,imported,bot=preview
    quota=Mock(return_value=(True,False))
    monkeypatch.setattr(linet,'_reserve_daily_link_quota',quota)
    run_preview(bot)
    quota.assert_not_called()


def test_expired_preview_is_rejected_even_when_in_worker_memory(preview):
    store,row,context,reply,imported,bot=preview
    state={'kind':linet.PLACE_CAROUSEL_KIND,'session_id':'old','user_id':'U1','created_at':time.time()-linet.MULTI_SELECT_TTL_SECONDS-10,'rows':[row],'log_context':context}
    store['old']=state
    linet.MULTI_SELECT_STATE['old']=state
    result,error=linet._load_place_carousel_state('old','U1')
    assert result is None
    assert error


@pytest.mark.parametrize('url',['https://maps.app.goo.gl/example','https://www.instagram.com/reel/ABC/','https://example.com/food-post','https://www.youtube.com/watch?v=example'])
def test_all_link_platforms_return_preview_without_collection_write(preview,url):
    store,row,context,reply,imported,bot=preview
    linet._run_url_message_job(bot,'U1',url,'U1',source_type='user',actor_line_user_id='U1')
    imported.assert_not_called()
    assert next(iter(store.values()))['msg']==url
    assert isinstance(bot.push_message.call_args_list[-1].args[1],FlexSendMessage)


def test_worker_uses_database_saved_state_instead_of_stale_memory(preview):
    store,row,context,reply,imported,bot=preview
    run_preview(bot)
    sid=next(iter(store))
    store[sid]={**store[sid],'saved':{'0':'already-saved'}}
    linet.MULTI_SELECT_STATE[sid]={**store[sid],'saved':{}}
    messages=linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},{'user_id':'U1','actor_line_user_id':'U1','chat_type':'user'})
    imported.assert_not_called()
    assert '收藏過' in messages[0].text


def test_unknown_type_is_confirmed_only_after_save_and_updates_original_card(preview,monkeypatch):
    store,row,context,reply,imported,bot=preview
    row.update(primary_type='toy_store',types=['toy_store','store'])
    pending={}
    monkeypatch.setattr(linet,'_save_pending_text_state',lambda sid,state:pending.__setitem__(sid,state))
    monkeypatch.setattr(linet,'_get_pending_text_state',lambda sid:pending.get(sid))
    monkeypatch.setattr(linet,'_delete_pending_text_state',lambda sid:pending.pop(sid,None))
    monkeypatch.setattr(linet,'_purge_expired_place_type_confirmation_states',lambda:None)
    run_preview(bot)
    assert pending=={}
    sid=next(iter(store))
    ctx={'user_id':'U1','actor_line_user_id':'U1','chat_type':'user','chat_group_id':''}
    messages=linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},ctx)
    imported.assert_not_called()
    assert '類型' in messages[0].text
    type_sid=next(iter(pending))
    linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},ctx)
    assert list(pending)==[type_sid]
    state=pending[type_sid]
    linet.apply_place_type_confirmation(type_sid,state,'attraction')
    assert imported.call_count==1
    assert store[sid]['saved']['0']=='p1'
    card=linet._build_place_carousel_flex(store[sid]).as_json_dict()
    assert card['quickReply']['items'][0]['action']['label']=='✅ 已收藏'
    linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},ctx)
    assert imported.call_count==1


def test_save_rechecks_access_before_any_import(preview,monkeypatch):
    store,row,context,reply,imported,bot=preview
    run_preview(bot)
    sid=next(iter(store))
    def denied(*a,**kw): raise PermissionError('revoked')
    monkeypatch.setattr(linet,'require_access',denied)
    with pytest.raises(PermissionError):
        linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},{'user_id':'U1','actor_line_user_id':'U1'})
    imported.assert_not_called()


def test_group_actor_gets_a_type_confirmation_bound_to_their_own_context(preview, monkeypatch):
    store,row,context,reply,imported,bot=preview
    row.update(primary_type='toy_store',types=['toy_store'])
    pending={}
    monkeypatch.setattr(linet,'_save_pending_text_state',lambda sid,state:pending.__setitem__(sid,state))
    monkeypatch.setattr(linet,'_get_pending_text_state',lambda sid:pending.get(sid))
    monkeypatch.setattr(linet,'_purge_expired_place_type_confirmation_states',lambda:None)
    run_preview(bot)
    sid=next(iter(store))
    alice={'user_id':'U1','actor_line_user_id':'Alice','chat_type':'group','chat_group_id':'C1'}
    bob={**alice,'actor_line_user_id':'Bob'}
    linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},alice)
    old_sid=store[sid]['pending_type_sessions']['0']
    linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},bob)
    new_sid=store[sid]['pending_type_sessions']['0']
    assert new_sid != old_sid
    assert pending[new_sid]['log_context']['actor_line_user_id']=='Bob'
    with pytest.raises(KeyError):
        linet.apply_place_type_confirmation(old_sid,pending[old_sid],'attraction')
    imported.assert_not_called()


def test_type_confirmation_is_claimed_inside_the_preview_lock(preview,monkeypatch):
    from contextlib import contextmanager
    store,row,context,reply,imported,bot=preview
    run_preview(bot)
    sid=next(iter(store))
    state={'preview_session_id':sid,'preview_index':0,'user_id':'U1','row':row,'log_context':context}
    store[sid]['pending_type_sessions']={'0':'type1'}
    locked=[]
    @contextmanager
    def lock(parent_sid):
        assert not locked
        locked.append(parent_sid)
        try: yield
        finally: locked.pop()
    def claim(type_sid, callback_context):
        assert locked == [sid]
        return state
    monkeypatch.setattr(linet,'_place_save_lock',lock)
    monkeypatch.setattr(linet,'_get_pending_text_state',lambda _:state)
    monkeypatch.setattr(linet,'_claim_place_type_confirmation_state',claim)
    monkeypatch.setattr(linet,'_cleanup_expired_place_type_confirmation_memory',lambda:None)
    linet.consume_place_type_confirmation('type1','restaurant',{'user_id':'U1',**context})
    assert imported.call_count==1
    assert store[sid]['saved']['0']=='p1'
