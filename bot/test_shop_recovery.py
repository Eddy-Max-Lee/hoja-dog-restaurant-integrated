#!/usr/bin/env python3
import sys

sys.path.append('/code/hoja_dog_integrated/bot/src')

import linet


def test_extract_shop_name_candidates_from_text():
    text = "阿齊 Archie ｜ 27食事\n3,836 likes, 55 comments - 27_food4 on March 12"
    names = linet._extract_shop_name_candidates_from_text(text)
    assert names, 'should extract at least one candidate'
    assert names[0] == '阿齊 Archie', f'unexpected first candidate: {names[0]}'


def test_extract_shop_name_from_ig_likes_caption_line():
    text = "3,836 likes, 55 comments - 27_food4 on March 12, 2026: 阿齊 Archie ｜ 27食事"
    names = linet._extract_shop_name_candidates_from_text(text)
    assert names, 'should extract candidate from likes/comments line'
    assert names[0] == '阿齊 Archie', f'unexpected first candidate: {names[0]}'


def test_recover_shop_from_text_with_google_hit():
    class FakeGeo:
        def enrich_restaurant_with_google(self, shop_name, address, strategy='robust', match_context=None):
            if shop_name == '阿齊 Archie':
                return {
                    'shop_name': '阿齊 Archie 餐酒館',
                    '_google_match_status': 'selected',
                    'google_address': '台北市大安區忠孝東路四段100號',
                    'gmap_link': 'https://maps.google.com/?q=test',
                    'rating': '4.5',
                    'latitude': '25.0',
                    'longitude': '121.5',
                }
            return {'shop_name': 'Unknown', 'google_address': 'Unknown'}

    text = '阿齊 Archie ｜ 27食事'
    recovered = linet._recover_shop_from_text_with_google(text, geo_manager=FakeGeo(), platform_name='Instagram')
    assert recovered is not None, 'expected recovery hit'
    assert recovered['shop_name'] == '阿齊 Archie 餐酒館'
    assert recovered['shop_addr'] == '台北市大安區忠孝東路四段100號'


def test_recover_shop_from_text_with_google_skip_non_ig():
    class FakeGeo:
        def enrich_restaurant_with_google(self, shop_name, address, strategy='robust', match_context=None):
            raise AssertionError('should not call google lookup for non-IG platform')

    text = '阿齊 Archie ｜ 27食事'
    recovered = linet._recover_shop_from_text_with_google(text, geo_manager=FakeGeo(), platform_name='Blog')
    assert recovered is None, 'non-IG should skip recovery'


def test_author_profile_name_detection():
    assert linet._looks_like_author_profile_name('日嚐 Daily Eater', 'dailyeater')
    assert not linet._looks_like_author_profile_name('桐花村 三義客家料理', '27_food4')


def main():
    test_extract_shop_name_candidates_from_text()
    test_extract_shop_name_from_ig_likes_caption_line()
    test_recover_shop_from_text_with_google_hit()
    test_recover_shop_from_text_with_google_skip_non_ig()
    test_author_profile_name_detection()
    print('RESULT=PASS: shop recovery fallback')


if __name__ == '__main__':
    main()
