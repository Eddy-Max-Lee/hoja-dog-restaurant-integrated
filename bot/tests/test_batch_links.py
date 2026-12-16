"""Bounded multi-link previews retain each card's original source."""
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
import linet
from hoja_place_core.models import ImportResult, PlaceType, DuplicateScope
from linebot.models import FlexSendMessage


@pytest.fixture
def batch(monkeypatch):
    store = {}
    monkeypatch.setattr(linet, 'MULTI_SELECT_STATE', {})
    monkeypatch.setattr(linet, '_save_multi_select_state', lambda sid, state: store.__setitem__(sid, state))
    monkeypatch.setattr(linet, '_get_multi_select_state', store.get)
    monkeypatch.setattr(linet, '_cleanup_multi_select_state', lambda: None)
    monkeypatch.setattr(linet, '_get_current_notebook_id', lambda **kw: 'personal:U1')
    monkeypatch.setattr(linet, '_lookup_notebook_by_id', lambda *a: {})
    monkeypatch.setattr(linet, '_notebook_display_name', lambda *a: '測試食記')
    monkeypatch.setattr(linet, '_place_save_lock', lambda sid: nullcontext())
    monkeypatch.setattr(linet, '_get_db_connection', Mock)
    monkeypatch.setattr(linet, 'require_access', lambda *a, **kw: None)
    monkeypatch.setattr(linet, '_prefetch_parking_cache_for_reply', lambda *a: None)
    monkeypatch.setattr(linet, '_parse_semantic_hoja_command', lambda *a, **kw: None)
    monkeypatch.setattr(linet, '_consume_pending_notebook_name', lambda *a, **kw: None)
    monkeypatch.setattr(linet, 'record_inbound_event', lambda *a: None)
    monkeypatch.setattr(linet, '_should_block_for_daily_quota', lambda *a: False)
    return store, Mock()


def row(name, url):
    return {'店家名稱': name, '店家地址': '台北市測試路1號',
            '貼文連結': url, 'primary_type': 'restaurant', 'types': ['restaurant'],
            'google_place_id': name, 'gmap_link': 'https://maps.google.com/?cid=1'}


def run(bot, urls):
    linet._run_url_batch_job(bot, 'U1', urls, 'U1', source_type='user',
                             quota_line_user_id='U1', actor_line_user_id='U1')


def test_extract_urls_with_spaces_newlines_chinese_punctuation_and_dedup():
    assert linet._extract_urls('收藏 https://a.test/1，https://b.test/2。\nhttps://a.test/1') == [
        'https://a.test/1', 'https://b.test/2']


@pytest.mark.parametrize('count', [1, 10, 11])
def test_webhook_link_limit_and_background_dispatch(batch, monkeypatch, count):
    store, bot = batch
    monkeypatch.setattr(linet, 'LineBotApi', lambda *a: bot)
    single, multiple = Mock(), Mock()
    monkeypatch.setattr(linet, '_dispatch_url_message_async', single)
    monkeypatch.setattr(linet, '_dispatch_url_batch_async', multiple, raising=False)
    urls = [f'https://example.com/{i}' for i in range(count)]
    linet._handle_line_event({'type': 'message', 'replyToken': 'token',
        'source': {'type': 'user', 'userId': 'U1'},
        'message': {'type': 'text', 'id': '1', 'text': '\n'.join(urls)}})
    if count > 10:
        single.assert_not_called()
        multiple.assert_not_called()
        text = bot.reply_message.call_args.args[1].text
        assert '10' in text and '狗糧' in text
    elif count == 1:
        single.assert_called_once()
    else:
        single.assert_not_called()
        assert multiple.call_args.args[2] == urls


def test_merges_single_and_multi_place_results_preserving_source_and_buttons(batch, monkeypatch):
    store, bot = batch
    urls = ['https://example.com/one', 'https://example.com/two']
    def parse(url, *a, **kw):
        if url == urls[0]:
            return {'place_data': row('A', url)}
        store['original'] = {'rows': [row('B', url), row('C', url)], 'platform': 'IG'}
        return {'place_carousel_sid': 'original'}
    monkeypatch.setattr(linet, 'categorize_url', parse)
    run(bot, urls)
    bot.push_message.assert_called_once()
    message = bot.push_message.call_args.args[1]
    assert isinstance(message, FlexSendMessage)
    payload = message.as_json_dict()
    cards = payload['contents']['contents']
    assert payload['contents']['type'] == 'carousel'
    assert len(cards) == 3
    source_urls = [[b['action']['uri'] for b in c['footer']['contents']
                    if b.get('action', {}).get('label') == '📱 原始貼文'][0] for c in cards]
    assert source_urls == [urls[0], urls[1], urls[1]]
    assert 'save_all' in payload['quickReply']['items'][0]['action']['data']


def test_batch_isolates_failure_and_still_returns_carousel(batch, monkeypatch):
    store, bot = batch
    urls = ['https://example.com/bad', 'https://example.com/good']
    def parse(url, *a, **kw):
        if url == urls[0]:
            raise TimeoutError('timeout')
        return {'place_data': row('Good', url)}
    monkeypatch.setattr(linet, 'categorize_url', parse)
    run(bot, urls)
    messages = [call.args[1] for call in bot.push_message.call_args_list]
    assert len(messages) == 2
    assert messages[0].as_json_dict()['contents']['type'] == 'carousel'
    assert '1' in messages[1].text and '逾時' in messages[1].text
    # LINE hides the previous message's quick replies once the summary arrives.
    assert 'save' in messages[-1].as_json_dict()['quickReply']['items'][0]['action']['data']


def test_output_limit_does_not_skip_parsing_remaining_links(batch, monkeypatch):
    store, bot = batch
    urls = [f'https://example.com/{i}' for i in range(10)]
    seen = []
    def parse(url, *a, **kw):
        seen.append(url)
        sid = 'source' + str(len(seen))
        store[sid] = {'rows': [row(f'{url}-{i}', url) for i in range(3)]}
        return {'place_carousel_sid': sid}
    monkeypatch.setattr(linet, 'categorize_url', parse)
    run(bot, urls)
    assert seen == urls
    calls = bot.push_message.call_args_list
    assert len(calls) == 2
    assert len(calls[0].args[1].as_json_dict()['contents']['contents']) == 10
    assert '10' in calls[1].args[1].text and '20' in calls[1].args[1].text


def test_batch_save_uses_original_urls_and_charges_each_source_once(batch, monkeypatch):
    store, bot = batch
    urls = ['https://example.com/a', 'https://example.com/b']
    monkeypatch.setattr(linet, 'categorize_url', lambda url, *a, **kw: {'place_data': row(url, url)})
    run(bot, urls)
    data = bot.push_message.call_args.args[1].as_json_dict()
    sid = linet._parse_postback_kv(data['quickReply']['items'][0]['action']['data'])['sid']
    quota = Mock(return_value=(True, True))
    imported = Mock(return_value=ImportResult('p1', 'personal:U1', PlaceType.RESTAURANT,
                                             DuplicateScope.NONE, 'linked', 0, ()))
    monkeypatch.setattr(linet, '_reserve_daily_link_quota', quota)
    monkeypatch.setattr(linet, 'handle_database_operations', imported)
    ctx = {'user_id': 'U1', 'actor_line_user_id': 'U1', 'chat_type': 'user'}
    linet.handle_place_carousel_postback({'sid': sid, 'act': 'save_all'}, ctx)
    assert [c.args[4] for c in imported.call_args_list] == urls
    assert quota.call_count == 2
    linet.handle_place_carousel_postback({'sid': sid, 'act': 'save_all'}, ctx)
    assert imported.call_count == 2 and quota.call_count == 2


def test_batch_dispatch_is_a_single_daemon_thread(batch, monkeypatch):
    store, bot = batch
    thread = Mock()
    monkeypatch.setattr(linet.threading, 'Thread', thread)
    urls = ['https://a.test', 'https://b.test']
    linet._dispatch_url_batch_async(bot, 'U1', urls, 'U1', source_type='user')
    assert thread.call_args.kwargs['target'] is linet._run_url_batch_job
    assert thread.call_args.kwargs['args'] == (bot, 'U1', urls, 'U1')
    assert thread.call_args.kwargs['daemon'] is True
    thread.return_value.start.assert_called_once()
    bot.push_message.assert_not_called()


def test_duplicate_links_are_only_parsed_once(batch, monkeypatch):
    store, bot = batch
    parse = Mock(side_effect=lambda url, *a, **kw: {'place_data': row('A', url)})
    monkeypatch.setattr(linet, 'categorize_url', parse)
    run(bot, ['https://a.test', 'https://a.test'])
    parse.assert_called_once()
    assert len(bot.push_message.call_args.args[1].as_json_dict()['contents']['contents']) == 1


def test_all_failed_links_return_one_bounded_summary(batch, monkeypatch):
    store, bot = batch
    monkeypatch.setattr(linet, 'categorize_url', lambda *a, **kw: None)
    run(bot, ['https://a.test', 'https://b.test'])
    bot.push_message.assert_called_once()
    assert '第 1 個' in bot.push_message.call_args.args[1].text
    assert '第 2 個' in bot.push_message.call_args.args[1].text


def test_batch_worker_rejects_over_limit_before_crawling(batch, monkeypatch):
    store, bot = batch
    parse = Mock()
    monkeypatch.setattr(linet, 'categorize_url', parse)
    run(bot, [f'https://example.com/{i}' for i in range(11)])
    parse.assert_not_called()
    assert '狗糧' in bot.push_message.call_args.args[1].text


def test_save_all_respects_quota_and_charges_multi_place_source_once(batch, monkeypatch):
    store, bot = batch
    urls = ['https://example.com/a', 'https://example.com/b']
    def parse(url, *a, **kw):
        store[url] = {'rows': [row(url + '1', url), row(url + '2', url)]}
        return {'place_carousel_sid': url}
    monkeypatch.setattr(linet, 'categorize_url', parse)
    run(bot, urls)
    data = bot.push_message.call_args.args[1].as_json_dict()
    sid = linet._parse_postback_kv(data['quickReply']['items'][0]['action']['data'])['sid']
    quota = Mock(side_effect=[(True, True), (False, False)])
    monkeypatch.setattr(linet, '_reserve_daily_link_quota', quota)
    imported = Mock(return_value=ImportResult('p1', 'personal:U1', PlaceType.RESTAURANT,
                                             DuplicateScope.NONE, 'linked', 0, ()))
    monkeypatch.setattr(linet, 'handle_database_operations', imported)
    messages = linet.handle_place_carousel_postback({'sid': sid, 'act': 'save_all'},
        {'user_id': 'U1', 'actor_line_user_id': 'U1', 'chat_type': 'user'})
    assert imported.call_count == 2
    assert [c.args[4] for c in imported.call_args_list] == [urls[0], urls[0]]
    assert quota.call_count == 2
    assert linet.DAILY_NLP_LIMIT_EXCEEDED_REPLY in messages[0].text


def test_exhausted_mixed_batch_only_parses_maps_and_saves_them_without_quota(batch,monkeypatch):
    store,bot=batch
    urls=['https://www.instagram.com/reel/example/','https://maps.app.goo.gl/ABC']
    monkeypatch.setattr(linet,'_should_block_for_daily_quota',lambda *a:True)
    parse=Mock(return_value={'place_data':row('Maps店',urls[1]),'quota_exempt':True})
    monkeypatch.setattr(linet,'categorize_url',parse)
    run(bot,urls)
    assert parse.call_count==1
    assert parse.call_args.args[0]==urls[1]
    sid=next(sid for sid,state in store.items() if state.get('batch_links'))
    reserve=Mock(side_effect=AssertionError('Maps-only fallback must not charge quota'))
    monkeypatch.setattr(linet,'_reserve_daily_link_quota',reserve)
    imported=Mock(return_value=ImportResult('p1','personal:U1',PlaceType.RESTAURANT,DuplicateScope.NONE,'linked',0,()))
    monkeypatch.setattr(linet,'handle_database_operations',imported)
    linet.handle_place_carousel_postback({'sid':sid,'act':'save_all'}, {'user_id':'U1','actor_line_user_id':'U1','chat_type':'user','chat_group_id':''})
    imported.assert_called_once()
    reserve.assert_not_called()


def test_save_all_still_saves_free_maps_after_an_over_quota_social_row(batch,monkeypatch):
    store,bot=batch
    urls=['https://www.instagram.com/reel/example/','https://maps.app.goo.gl/ABC']
    monkeypatch.setattr(linet,'categorize_url',lambda url,*a,**kw:{'place_data':row(url,url),'quota_exempt':url==urls[1]})
    run(bot,urls)
    sid=next(sid for sid,state in store.items() if state.get('batch_links'))
    monkeypatch.setattr(linet,'_reserve_daily_link_quota',lambda *a:(False,False))
    imported=Mock(return_value=ImportResult('p1','personal:U1',PlaceType.RESTAURANT,DuplicateScope.NONE,'linked',0,()))
    monkeypatch.setattr(linet,'handle_database_operations',imported)
    linet.handle_place_carousel_postback({'sid':sid,'act':'save_all'}, {'user_id':'U1','actor_line_user_id':'U1','chat_type':'user','chat_group_id':''})
    imported.assert_called_once()
    assert imported.call_args.args[4]==urls[1]
