from urllib.parse import parse_qs, urlsplit

import pytest
from itsdangerous import BadSignature

import place_share


def test_native_share(monkeypatch):
    monkeypatch.delenv("FOODIEDOG_SHARE_PICKER_ENABLED", raising=False)
    uri = place_share.share_action("茶 & 咖啡", {"店家地址": "台南", "sid": "private"}, "https://maps.app.goo.gl/abc")["uri"]
    assert uri.startswith("https://line.me/R/share?text=")
    assert parse_qs(urlsplit(uri).query)["text"] == ["🐶 貪吃狗推薦｜茶 & 咖啡\n台南\nhttps://maps.app.goo.gl/abc"]
    long_uri = place_share.share_action("茶"*48, {"店家地址": "南"*80}, "")["uri"]
    assert len(long_uri) <= 1000


def test_share_card(monkeypatch):
    monkeypatch.setenv("FOODIEDOG_SHARE_PICKER_ENABLED", "1")
    monkeypatch.setenv("FOODIEDOG_SHARE_LIFF_ID", "test")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-secret")
    action = place_share.share_action("麵店", {"店家地址": "台北", "評語": "private"}, "https://twtools.xyz/u/private")
    assert action["uri"].startswith("https://liff.line.me/test?p=")
    token = action["uri"].split("?p=")[1]
    place = place_share.serializer().loads(token)
    assert "private" not in str(place)
    with pytest.raises(BadSignature):
        place_share.serializer().loads(token + "x")
    message = place_share.shared_message(place)
    buttons = message["contents"]["footer"]["contents"]
    assert all(b["action"]["type"] == "uri" for b in buttons)
    assert buttons[1]["action"]["uri"].startswith("https://www.google.com/maps/search/")
    assert buttons[0]["action"]["uri"].startswith("https://line.me/R/oaMessage/")
