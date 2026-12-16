import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import myPostCrawl
from myPostCrawl import PostManager


@pytest.fixture(autouse=True)
def _fresh_cookie_state(monkeypatch):
    monkeypatch.setattr(PostManager, "_ig_cookie_stale_until", 0.0)


class _Response:
    def __init__(self, status_code=302, location=""):
        self.status_code = status_code
        self.headers = {"Location": location} if location else {}


def _config(values):
    return staticmethod(lambda key: values.get(key, ""))


def test_share_link_is_expanded_to_post_url_without_cookies(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _Response(location="https://www.instagram.com/p/CxcJxarr5X6/?avpt=abc")

    monkeypatch.setattr(myPostCrawl.requests, "get", fake_get)

    resolved = PostManager._resolve_instagram_share_url("https://www.instagram.com/share/HMqAgFYNO")

    assert resolved == "https://www.instagram.com/p/CxcJxarr5X6/?avpt=abc"
    assert calls[0][1]["allow_redirects"] is False
    assert "cookies" not in calls[0][1]


def test_share_reel_link_is_expanded(monkeypatch):
    monkeypatch.setattr(
        myPostCrawl.requests, "get",
        lambda url, **kwargs: _Response(location="https://www.instagram.com/reel/DfMc2UuSbfk/?jplx=x"),
    )
    assert PostManager._resolve_instagram_share_url("https://instagram.com/share/reel/BAZhEKBSCT") == (
        "https://www.instagram.com/reel/DfMc2UuSbfk/?jplx=x"
    )


def test_share_link_left_alone_when_redirect_is_not_a_post(monkeypatch):
    monkeypatch.setattr(myPostCrawl.requests, "get", lambda url, **kwargs: _Response(location="https://www.instagram.com/"))
    url = "https://www.instagram.com/share/ENmMfQybi"
    assert PostManager._resolve_instagram_share_url(url) == url


def test_share_link_left_alone_on_network_error(monkeypatch):
    def boom(url, **kwargs):
        raise myPostCrawl.requests.ConnectionError("offline")

    monkeypatch.setattr(myPostCrawl.requests, "get", boom)
    url = "https://www.instagram.com/share/ENmMfQybi"
    assert PostManager._resolve_instagram_share_url(url) == url


def test_regular_post_urls_skip_share_resolution(monkeypatch):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("no request expected")

    monkeypatch.setattr(myPostCrawl.requests, "get", unexpected)
    url = "https://www.instagram.com/reel/DgRCZi2JLeL/"
    assert PostManager._resolve_instagram_share_url(url) == url


def test_normalize_instagram_url_accepts_missing_www():
    assert PostManager._normalize_instagram_url("https://instagram.com/reels/AbC_1/?x=1") == (
        "https://www.instagram.com/reel/AbC_1/",
        "AbC_1",
    )


def _attempts(monkeypatch, with_cookie, without_cookie):
    calls = []

    def fake_once(url, use_cookies=True):
        calls.append((url, use_cookies))
        return with_cookie if use_cookies else without_cookie

    monkeypatch.setattr(PostManager, "_get_ig_post_once", staticmethod(fake_once))
    monkeypatch.setattr(PostManager, "_resolve_instagram_share_url", staticmethod(lambda url: url))
    return calls


def test_stale_cookie_falls_back_to_anonymous_fetch(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "optional", "ig_cookie": "sessionid=old"}))
    calls = _attempts(monkeypatch, ("unknown_user", "Unknown", {}), ("fceatfoods", "📍ゆふいんベアーズ", {}))

    result = PostManager.getIgPost("https://www.instagram.com/reel/DgRCZi2JLeL/")

    assert result[:2] == ("fceatfoods", "📍ゆふいんベアーズ")
    assert [use for _url, use in calls] == [True, False]


def test_stale_cookie_is_remembered_so_next_link_goes_anonymous_first(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "optional", "ig_cookie": "sessionid=old"}))
    calls = _attempts(monkeypatch, ("unknown_user", "Unknown", {}), ("a", "內文", {}))

    PostManager.getIgPost("https://www.instagram.com/p/first/")
    PostManager.getIgPost("https://www.instagram.com/p/second/")

    assert [use for _url, use in calls] == [True, False, False]


def test_cookie_rescue_clears_stale_flag(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "optional", "ig_cookie": "sessionid=new"}))
    monkeypatch.setattr(PostManager, "_ig_cookie_stale_until", 9e18)
    calls = _attempts(monkeypatch, ("a", "需要登入的內文", {}), ("unknown_user", "Unknown", {}))

    assert PostManager.getIgPost("https://www.instagram.com/p/private/")[1] == "需要登入的內文"
    assert [use for _url, use in calls] == [False, True]
    assert PostManager._ig_cookie_stale_until == 0.0


def test_cookie_success_does_not_retry(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "optional", "ig_cookie": "sessionid=ok"}))
    calls = _attempts(monkeypatch, ("a", "內文", {}), ("b", "不該用到", {}))

    assert PostManager.getIgPost("https://www.instagram.com/p/x/")[:2] == ("a", "內文")
    assert len(calls) == 1


def test_required_cookie_mode_never_retries_anonymously(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "required", "ig_cookie": "sessionid=old"}))
    calls = _attempts(monkeypatch, ("unknown_user", "Unknown", {}), ("b", "內文", {}))

    assert PostManager.getIgPost("https://www.instagram.com/p/x/")[1] == "Unknown"
    assert len(calls) == 1


def test_no_cookie_configured_means_single_attempt(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "optional"}))
    monkeypatch.delenv("IG_COOKIE", raising=False)
    calls = _attempts(monkeypatch, ("unknown_user", "Unknown", {}), ("b", "內文", {}))

    PostManager.getIgPost("https://www.instagram.com/p/x/")
    assert len(calls) == 1


def test_get_ig_post_resolves_share_link_first(monkeypatch):
    monkeypatch.setattr(PostManager, "_get_global_config", _config({}))
    seen = []
    monkeypatch.setattr(
        PostManager, "_resolve_instagram_share_url",
        staticmethod(lambda url: "https://www.instagram.com/p/CxcJxarr5X6/"),
    )
    monkeypatch.setattr(
        PostManager, "_get_ig_post_once",
        staticmethod(lambda url, use_cookies=True: seen.append(url) or ("a", "內文", {})),
    )

    PostManager.getIgPost("https://www.instagram.com/share/HMqAgFYNO")
    assert seen == ["https://www.instagram.com/p/CxcJxarr5X6/"]


def test_unreadable_profile_does_not_invent_post_text(monkeypatch):
    class EmptyResponse:
        ok = False
        headers = {}
        text = ""

    monkeypatch.setattr(PostManager, "_get_global_config", _config({"ig_cookie_mode": "off"}))
    monkeypatch.setattr(myPostCrawl.requests, "get", lambda *args, **kwargs: EmptyResponse())
    monkeypatch.setenv("POST_CRAWL_USE_SELENIUM", "0")
    monkeypatch.setenv("IG_PREVIEW_IMAGE_CACHE_ENABLED", "0")

    author, text, _seed = PostManager.getIgPost("https://www.instagram.com/example_restaurant/")

    assert author == "example_restaurant"
    assert text == "Unknown"
