import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import myPostCrawl


class _FakeResponse:
    def __init__(self, status_code=200, text="", content_type="text/html"):
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")
        self.headers = {"Content-Type": content_type}
        self.ok = 200 <= status_code < 300

    def json(self):
        raise ValueError("not json")


def test_instagram_reels_url_is_normalized_to_reel():
    normalized, shortcode = myPostCrawl.PostManager._normalize_instagram_url(
        "https://www.instagram.com/reels/DcJRKMtSvEP/?igsh=example"
    )

    assert normalized == "https://www.instagram.com/reel/DcJRKMtSvEP/"
    assert shortcode == "DcJRKMtSvEP"


def test_authenticated_browser_fallback_recovers_caption_from_static_shell(monkeypatch):
    shell_html = "<html><head><title>Instagram</title></head><body></body></html>"
    browser_html = """
        <html><head>
          <meta property="og:description" content="12 likes, 3 comments - tian_skylove on August 17, 2026: &quot;完整餐廳貼文內容&quot;">
        </head></html>
    """

    def fake_config(key):
        return {
            "ig_cookie_mode": "optional",
            "ig_cookie": "sessionid=secret; ds_user_id=123",
        }.get(key, "")

    def fake_get(url, **_kwargs):
        if "__a=1" in url:
            return _FakeResponse(404, shell_html)
        if "/oembed/" in url:
            return _FakeResponse(400, "bad request")
        return _FakeResponse(200, shell_html)

    browser_calls = []

    def fake_browser_fetch(url, cookies):
        browser_calls.append((url, cookies))
        return browser_html

    monkeypatch.setattr(myPostCrawl.PostManager, "_get_global_config", staticmethod(fake_config))
    monkeypatch.setattr(myPostCrawl.requests, "get", fake_get)
    monkeypatch.setattr(
        myPostCrawl.PostManager,
        "_fetch_instagram_browser_html",
        staticmethod(fake_browser_fetch),
        raising=False,
    )

    author, text, _seed = myPostCrawl.PostManager.getIgPost(
        "https://www.instagram.com/reels/DcJRKMtSvEP/"
    )

    assert browser_calls == [
        (
            "https://www.instagram.com/reel/DcJRKMtSvEP/",
            {"sessionid": "secret", "ds_user_id": "123"},
        )
    ]
    assert author == "tian_skylove"
    assert "完整餐廳貼文內容" in text
