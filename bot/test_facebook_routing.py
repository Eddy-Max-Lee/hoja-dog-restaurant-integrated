import sys

from bs4 import BeautifulSoup

sys.path.append('/code/hoja_dog_integrated/bot/src')
from myPostCrawl import PostManager


def test_extract_facebook_target_url_from_login_redirect():
    redirected = (
        "https://www.facebook.com/login/?next="
        "https%3A%2F%2Fwww.facebook.com%2Fstory.php%3Fstory_fbid%3D907750785168651"
        "%26id%3D100078012141177%26mibextid%3DwwXIfr"
    )
    assert PostManager._extract_facebook_target_url(redirected) == (
        "https://www.facebook.com/story.php?story_fbid=907750785168651"
        "&id=100078012141177&mibextid=wwXIfr"
    )


def test_detect_facebook_login_wall():
    html = '<html><body><form id="loginform" action="/login/device-based/regular/login/"></form></body></html>'
    assert PostManager._is_facebook_login_wall("https://www.facebook.com/login/?next=abc", html) is True
    assert PostManager._is_facebook_login_wall("https://www.facebook.com/story.php?id=1", "<html></html>") is False


def test_extract_facebook_author_and_text_from_dom():
    html = """
    <html>
      <head><title>美食公社的貼文</title></head>
      <body>
        <div role="main">
          <div dir="auto">陳希傑 發佈於美食公社</div>
          <div dir="auto">#阿達師牛肉麵</div>
          <div dir="auto">新北市板橋區</div>
          <div dir="auto">這家是我很多吃貨朋友的愛店</div>
        </div>
      </body>
    </html>
    """
    author, text = PostManager._extract_facebook_author_and_text(BeautifulSoup(html, "html.parser"))
    assert author == "美食公社的貼文"
    assert "#阿達師牛肉麵" in text
    assert "這家是我很多吃貨朋友的愛店" in text


if __name__ == "__main__":
    test_extract_facebook_target_url_from_login_redirect()
    test_detect_facebook_login_wall()
    test_extract_facebook_author_and_text_from_dom()
    print("RESULT=PASS: facebook crawler helpers")
