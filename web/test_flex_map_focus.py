from pathlib import Path
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
from web import main
from test_map_long_press_center import _extract_js_function


def test_redirect_preserves_recommended_restaurant():
    main.app.config.update(TESTING=True, SECRET_KEY='test')
    with main.app.test_client() as client, patch.object(main, '_current_user_id', return_value='U' + 'a' * 32):
        response = client.get('/u/redirect', query_string={
            'notebook_id': 'personal:' + 'U' + 'a' * 32,
            'focus_title': '雞排 & 拉麵', 'focus_address': '饒河街169號',
        })
    query = parse_qs(urlsplit(response.location).query)
    assert query.get('focus_title') == ['雞排 & 拉麵']
    assert query.get('focus_address') == ['饒河街169號']


def test_target_selection_and_missing_target_do_not_pick_another_restaurant():
    source = (Path(__file__).parent / 'templates/test_v2.html').read_text()
    script = _extract_js_function(source, 'findInitialFocusIndex') + '''
    const assert = require('node:assert/strict');
    const rows = [{title:'別家',address:'A'}, {title:'雞排',address:'B'}, {title:'雞排',address:'C'}];
    assert.equal(findInitialFocusIndex(rows, '雞排', 'C'), 2);
    assert.equal(findInitialFocusIndex(rows, '雞排', 'D'), -1);
    '''
    subprocess.run(['node', '-e', script], check=True)


def test_card_scroll_aligns_title_inside_list_without_scrolling_ancestors():
    source = (Path(__file__).parent / 'templates/test_v2.html').read_text()
    script = _extract_js_function(source, 'scrollLocationCardIntoView') + '''
    const assert = require('node:assert/strict');
    let result;
    const list = {scrollTop:180, getBoundingClientRect:()=>({top:600}), scrollTo:opts=>result=opts};
    const document = {getElementById:()=>list};
    const card = {getBoundingClientRect:()=>({top:730, height:650})};
    scrollLocationCardIntoView(card);
    assert.equal(result.top, 304);
    '''
    subprocess.run(['node', '-e', script], check=True)


def test_focus_survives_line_login_with_and_without_coordinates():
    from unittest.mock import Mock
    user_id = 'U' + 'a' * 32
    group_id = 'C' + 'b' * 32
    for center in ({}, {'lat': '25', 'lng': '121'}):
        with main.app.test_client() as client, \
                patch.object(main, '_line_login_channel_id', return_value='test'), \
                patch.object(main, '_line_login_channel_secret', return_value='test'), \
                patch.object(main.requests, 'post', return_value=Mock(status_code=200, json=lambda: {'access_token': 'test'})), \
                patch.object(main.requests, 'get', return_value=Mock(status_code=200, json=lambda: {'userId': user_id})):
            response = client.get('/u/redirect', query_string={
                'notebook_id': 'group:' + group_id, 'focus_title': '雞排', 'focus_address': '地址',
                'chat_context': 'group', 'chat_group_id': group_id, **center,
            })
            assert response.status_code == 302
            state = parse_qs(urlsplit(response.location).query)['state'][0]
            callback = next(rule.rule for rule in main.app.url_map.iter_rules() if rule.endpoint == 'line_redirect_callback')
            response = client.get(callback, query_string={'code': 'test', 'state': state})
            query = parse_qs(urlsplit(response.location).query)
            assert query['focus_title'] == ['雞排']
            assert query['focus_address'] == ['地址']
            assert query['notebook_id'] == ['group:' + group_id]
            assert query['chat_group_id'] == [group_id]
