#!/usr/bin/env python3
import sys
sys.path.append('/code/hoja_dog_integrated/bot/src')
import linet
from myPostCrawl import PostManager

TEST_URLS = [
    'https://www.instagram.com/reel/DV041xlEavy/?igsh=YWl3NGdzd3lsNXR2',
    'https://www.instagram.com/reel/DVyVklGEpZf/?igsh=MW9yaW81Mjhzb3lhdw==',
    'https://www.instagram.com/reel/DU5SqZ6AcIp/?igsh=dGcydnlzdTI4cGpv',
    'https://blog.gungunfondue.com.tw/hsinchu-food/hsinchu-tasty-food',
    'https://www.instagram.com/reel/DSuhPl4ksxY/?igsh=MXBhandhNHk4aWd3cw==',
]


def main():
    out = []

    # 1) 你指定的錯例：不應該把作者名當店名
    a, t = PostManager.getIgPost(TEST_URLS[0])
    cands = linet._extract_shop_name_candidates_from_text(t, max_count=5)
    out.append({'url': TEST_URLS[0], 'author': a, 'cands': cands})
    assert any('金大方' in x for x in cands), f'DV041 should include 金大方 candidate: {cands}'
    assert not linet._looks_like_author_profile_name('金大方職人雞湯鍋物', a)

    # 2) 其餘 4 篇只檢查有候選，避免過度擬合
    for u in TEST_URLS[1:]:
        if 'blog.gungunfondue.com.tw' in u:
            a2, t2 = PostManager.getGenericPost(u)
        else:
            a2, t2 = PostManager.getIgPost(u)
        c2 = linet._extract_shop_name_candidates_from_text(t2, max_count=5)
        out.append({'url': u, 'author': a2, 'cands': c2})
        assert c2, f'no candidates for {u}'

    print('RESULT=PASS: candidate rules regression (5 posts)')
    for row in out:
        print(row)


if __name__ == '__main__':
    main()
