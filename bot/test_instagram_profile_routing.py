import sys

sys.path.append('/code/hoja_dog_integrated/bot/src')
from myPostCrawl import PostManager


def test_extract_instagram_profile_username():
    assert PostManager._extract_instagram_profile_username('https://www.instagram.com/infiore891?igsh=abc') == 'infiore891'
    assert PostManager._extract_instagram_profile_username('https://www.instagram.com/reel/abc123/') is None
    assert PostManager._extract_instagram_profile_username('https://www.instagram.com/p/abc123/') is None
    assert PostManager._extract_instagram_profile_username('https://www.instagram.com/accounts/login/') is None
