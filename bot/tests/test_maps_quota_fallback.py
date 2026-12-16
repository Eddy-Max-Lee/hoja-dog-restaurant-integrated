"""Exhausted Maps quota must not invoke AI or prevent an explicit save."""
import sys,json
from pathlib import Path
from unittest.mock import Mock
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import linet
import myGeo
from test_link_save_preview import preview,run_preview

@pytest.mark.parametrize('url,expected',[
 ('https://maps.app.goo.gl/ABC',True),('https://goo.gl/maps/ABC',True),
 ('https://www.google.com/maps/place/Test',True),('https://www.google.co.uk/maps/place/Test',True),
 ('https://www.google.de/maps/place/Test',True),('https://maps.google.com.hk/?q=Test',True),
 ('https://google.fake/maps/place/Test',False),('https://maps.google.com/?q=Test',True),
 ('https://www.google.com.tw/maps/search/?api=1&query=Test',True),('https://g.page/test',True),
 ('https://evil.example/google.com/maps',False),('https://google.com.evil.example/maps',False),
 ('https://example.com/?url=https://maps.app.goo.gl/ABC',False),('https://google.com/maps-fake',False)])
def test_maps_exemption_requires_a_genuine_maps_host_and_path(url,expected):
    assert linet._is_google_maps_url(url) is expected


def test_exhausted_maps_uses_only_direct_parser(monkeypatch):
    meta={'shop_name':'測試店','google_address':'測試路1號','latitude':'25','longitude':'121',
          'gmap_link':'https://www.google.com/maps/?q=place_id:C1','place_id':'C1',
          'primary_type':'restaurant','types':['restaurant'],'rating':'4.5'}
    geo=Mock()
    geo.get_restaurant_from_google_map_link.return_value=meta
    monkeypatch.setattr(linet,'GeoManager',lambda:geo)
    monkeypatch.setattr(linet,'_should_block_for_daily_quota',lambda *a:True)
    monkeypatch.setattr(linet,'_build_event_log_context',lambda **kw:{'notebook_id':'personal:U1'})
    monkeypatch.setattr(linet,'_log_hoja_event',lambda **kw:None)
    normal=Mock(side_effect=AssertionError('normal crawl/enrichment must not run'))
    monkeypatch.setattr(linet.PostManager,'getGmapPost',normal)
    ai=Mock(side_effect=AssertionError('AI must not run'))
    monkeypatch.setattr(linet,'HugginManager',ai)
    reply=linet.categorize_url('https://maps.app.goo.gl/ABC','U1',quota_line_user_id='U1')
    assert reply['place_data']['店家名稱']=='測試店'
    assert reply['quota_exempt'] is True
    assert not reply.get('super_bad_pending')
    geo.get_restaurant_from_google_map_link.assert_called_once_with('https://maps.app.goo.gl/ABC',attach_super_bad=False,parse_only=True)
    normal.assert_not_called()
    ai.assert_not_called()


def test_direct_maps_parser_does_not_enrich_or_scan_with_ai():
    manager=myGeo.GeoManager.__new__(myGeo.GeoManager)
    manager._gmaps_client=object()
    manager._resolve_google_map_final_url=lambda url:'https://www.google.com/maps/?q=place_id:C1'
    manager._places_new_details=lambda _: {'id':'C1','displayName':{'text':'測試店'},'formattedAddress':'測試路1號','types':['restaurant'],'primaryType':'restaurant'}
    manager.enrich_restaurant_with_google=Mock(side_effect=AssertionError('AI enrichment forbidden'))
    manager._attach_super_bad_review=Mock(side_effect=AssertionError('AI review forbidden'))
    result=manager.get_restaurant_from_google_map_link('https://maps.app.goo.gl/ABC',parse_only=True,attach_super_bad=False)
    assert result['shop_name']=='測試店'
    manager.enrich_restaurant_with_google.assert_not_called()


def test_maps_exemption_survives_preview_and_explicit_save(preview,monkeypatch):
    store,row,context,reply,imported,bot=preview
    reply['quota_exempt']=True
    reserve=Mock(side_effect=AssertionError('pure Maps must not reserve or charge quota'))
    monkeypatch.setattr(linet,'_reserve_daily_link_quota',reserve)
    run_preview(bot)
    imported.assert_not_called()
    sid=next(iter(store))
    result=linet.handle_place_carousel_postback({'sid':sid,'act':'save','idx':'0'},{'user_id':'U1',**context})
    assert '已收藏' in result[0].text
    imported.assert_called_once()
    reserve.assert_not_called()


@pytest.mark.parametrize('url,dispatch',[('https://maps.app.goo.gl/ABC',True),('https://www.instagram.com/reel/ABC/',False),('https://evil.example/google.com/maps',False)])
def test_webhook_allows_only_maps_after_quota_exhaustion(monkeypatch,url,dispatch):
    bot=Mock()
    monkeypatch.setattr(linet,'LINE_CHANNEL_ACCESS_TOKEN','test-token')
    monkeypatch.setattr(linet,'LINE_CHANNEL_SECRET','test-secret')
    monkeypatch.setattr(linet,'LineBotApi',lambda _:bot)
    monkeypatch.setattr(linet,'WebhookHandler',lambda _:Mock())
    monkeypatch.setattr(linet,'record_inbound_event',lambda *a:None)
    monkeypatch.setattr(linet,'_should_block_for_daily_quota',lambda *a:True)
    dispatcher=Mock()
    monkeypatch.setattr(linet,'_dispatch_url_message_async',dispatcher)
    payload={'events':[{'type':'message','replyToken':'token','source':{'type':'user','userId':'line-user'},'message':{'id':'test','type':'text','text':url}}]}
    response=linet.app.test_client().post('/callback',json=payload,headers={'X-Line-Signature':'test'})
    assert response.status_code==200
    assert bool(dispatcher.call_count) is dispatch


def test_no_google_key_does_not_start_an_ai_scan_in_parse_only_mode():
    manager=myGeo.GeoManager.__new__(myGeo.GeoManager)
    manager._gmaps_client=None
    manager._attach_super_bad_review=Mock(side_effect=AssertionError('AI forbidden even with default scan option'))
    result=manager.get_restaurant_from_google_map_link('https://maps.app.goo.gl/ABC',parse_only=True)
    assert result['shop_name']=='Unknown'
    manager._attach_super_bad_review.assert_not_called()


def test_parse_only_without_address_does_not_fall_back_to_normal_enrichment(monkeypatch):
    geo=Mock()
    geo.get_restaurant_from_google_map_link.return_value={'shop_name':'Unknown','google_address':'Unknown'}
    monkeypatch.setattr(linet,'GeoManager',lambda:geo)
    monkeypatch.setattr(linet,'_should_block_for_daily_quota',lambda *a:True)
    monkeypatch.setattr(linet,'_build_event_log_context',lambda **kw:{})
    monkeypatch.setattr(linet,'_log_hoja_event',lambda **kw:None)
    reply=linet.categorize_url('https://maps.app.goo.gl/ABC','U1')
    assert not reply.get('_pending_place_import')
    assert geo.get_restaurant_from_google_map_link.call_count==1
