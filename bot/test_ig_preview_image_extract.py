import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")
from myPostCrawl import PostManager


def test_extract_ig_preview_from_oembed_thumbnail():
    url = PostManager._extract_ig_preview_image_url(
        oembed_payload={"thumbnail_url": "https://example.com/a.jpg"},
        html_content="",
    )
    assert url == "https://example.com/a.jpg"


def test_extract_ig_preview_from_og_image():
    html = '<meta property="og:image" content="https://cdn.example.com/x.png" />'
    url = PostManager._extract_ig_preview_image_url(oembed_payload=None, html_content=html)
    assert url == "https://cdn.example.com/x.png"

