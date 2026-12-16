import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from action_uri import normalize_phone_uri, normalize_web_uri


def test_web_uri_rejects_sentinels_and_unsafe_schemes():
    for value in (None, "", "Unknown", "不知道", "none", "null", "javascript:alert(1)", "ftp://example.com"):
        assert normalize_web_uri(value) == ""


def test_web_uri_accepts_only_absolute_http_urls():
    assert normalize_web_uri(" https://maps.example/store ") == "https://maps.example/store"
    assert normalize_web_uri("http://example.com/path") == "http://example.com/path"
    assert normalize_web_uri("//example.com/path") == ""


def test_phone_uri_normalizes_a_dialable_number():
    assert normalize_phone_uri("(02) 2345-6789") == "tel:0223456789"
    assert normalize_phone_uri("不知道") == ""
    assert normalize_phone_uri("02-ABC") == ""
