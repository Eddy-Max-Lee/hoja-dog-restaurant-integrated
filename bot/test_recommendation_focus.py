import ast
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit, urlencode


def test_recommendation_button_carries_notebook_and_exact_restaurant():
    tree = ast.parse((Path(__file__).parent / 'src/linet.py').read_text())
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_build_recommendation_reply')
    ns = dict(
        _current_notebook_owner_key=lambda *a: 'owner',
        _get_recommendation_session=lambda *a: {},
        _extract_location_hints=lambda *a: ['台北'],
        _merge_unique_keywords=lambda *a: [],
        _save_recommendation_session=lambda *a: None,
        _search_current_notebook_restaurants=lambda **kw: {
            'rows': [{'name': '雞排 & 拉麵', 'addr': '饒河街169號', 'link': 'https://example.com/maps'}],
            'notebook': {'notebook_id': 'group:abc', 'notebook_name': '拉麵'},
        },
        _is_unknown_value=lambda v: not v,
        FlexSendMessage=lambda **kw: SimpleNamespace(**kw),
        FLEX_COLOR_TEXT='#000000', FLEX_COLOR_SUBTEXT='#000000', FLEX_COLOR_PRIMARY='#000000',
        FLEX_COLOR_ACCENT='#000000', FLEX_COLOR_BG='#ffffff', urlencode=urlencode,
        web_url=lambda path: f'https://twtools.xyz{path}',
    )
    exec(compile(ast.Module(body=[func], type_ignores=[]), '<recommendation>', 'exec'), ns)
    flex = ns['_build_recommendation_reply']('台北推薦', 'Utest', source_type='group', group_id='abc')
    action = next(b['action'] for b in flex.contents['footer']['contents'] if b['action']['label'] == '打開食記')
    query = parse_qs(urlsplit(action['uri']).query)
    assert query.get('notebook_id') == ['group:abc']
    assert query.get('focus_title') == ['雞排 & 拉麵']
    assert query.get('focus_address') == ['饒河街169號']
    assert query.get('chat_group_id') == ['abc']
