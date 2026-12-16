#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

import linet


def main():
    original_handler = linet._handle_social_post
    calls = []

    def fake_handler(msg, user_id, crawler_fn, platform_name, google_strategy=None, **kwargs):
        calls.append(
            {
                "msg": msg,
                "user_id": user_id,
                "crawler_name": getattr(crawler_fn, "__name__", str(crawler_fn)),
                "platform_name": platform_name,
                "google_strategy": google_strategy,
                "kwargs": dict(kwargs),
            }
        )
        return {"text": f"ROUTED:{platform_name}", "crawler": getattr(crawler_fn, "__name__", "unknown")}

    linet._handle_social_post = fake_handler
    try:
        user_id = "u_test"

        r = linet.categorize_url("https://www.instagram.com/p/ABC123/", user_id)
        assert r["text"] == "ROUTED:IG"
        assert r["crawler"] == "getIgPost"

        r = linet.categorize_url("https://www.facebook.com/reel/123456", user_id)
        assert r["text"] == "ROUTED:FB"
        assert r["crawler"] == "getFbPost"

        r = linet.categorize_url("https://fb.watch/abcdEFGH/", user_id)
        assert r["text"] == "ROUTED:FB"
        assert r["crawler"] == "getFbPost"

        r = linet.categorize_url("https://www.tiktok.com/@demo/video/1234567890", user_id)
        assert r["text"] == "ROUTED:TikTok"
        assert r["crawler"] == "getTkPost"

        r = linet.categorize_url("https://www.xiaohongshu.com/explore/abc123", user_id)
        assert r["text"] == "ROUTED:小紅書"
        assert r["crawler"] == "getRbPost"

        r = linet.categorize_url("https://xhslink.com/abc123", user_id)
        assert r["text"] == "ROUTED:小紅書"
        assert r["crawler"] == "getRbPost"

        r = linet.categorize_url("https://www.youtube.com/shorts/abcd1234", user_id)
        assert r["text"] == "ROUTED:YouTube"
        assert r["crawler"] == "getYtPost"

        r = linet.categorize_url("https://youtu.be/abcd1234", user_id)
        assert r["text"] == "ROUTED:YouTube"
        assert r["crawler"] == "getYtPost"

        r = linet.categorize_url("https://www.youtube.com/watch?v=abcd1234", user_id)
        assert r["text"] == "ROUTED:YouTube"
        assert r["crawler"] == "getYtPost"

        r = linet.categorize_url("https://maps.app.goo.gl/NuqagzmqknfwaonM7", user_id)
        assert r["text"] == "ROUTED:Google Maps"
        assert r["crawler"] == "getGmapPost"

        r = linet.categorize_url("https://www.google.com/maps/place/Taipei+101", user_id)
        assert r["text"] == "ROUTED:Google Maps"
        assert r["crawler"] == "getGmapPost"

        r = linet.categorize_url("https://example.com/path", user_id)
        assert r["text"] == "ROUTED:網站文章"
        assert r["crawler"] == "getGenericPost"

        r = linet.categorize_url("hello world", user_id)
        assert "你的狗勾等級還不支援" in r["text"]

        assert len(calls) == 12
        print("RESULT=PASS: categorize_url routes all target platforms correctly")
    finally:
        linet._handle_social_post = original_handler


if __name__ == "__main__":
    main()
