#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

import linet


def main():
    assert linet._website_button_label("https://www.facebook.com/demo") == "打開FB"
    assert linet._website_button_label("https://fb.me/demo") == "打開FB"

    assert linet._website_button_label("https://www.instagram.com/explore/locations/123/abc/") == "打開IG"
    assert linet._website_button_label("https://instagram.com/p/ABC123/") == "打開IG"

    assert linet._website_button_label("inline.app/booking/123") == "打開inline"
    assert linet._website_button_label("https://www.opentable.com/r/demo") == "打開OpenTable"
    assert linet._website_button_label("https://www.tablecheck.com/shops/demo/reserve") == "打開TableCheck"

    assert linet._website_button_label("https://www.ubereats.com/tw/store/demo") == "打開Uber Eats"
    assert linet._website_button_label("https://www.foodpanda.com.tw/restaurant/demo") == "打開foodpanda"
    assert linet._website_button_label("https://food.grab.com/tw/zh/restaurant/demo") == "打開Grab"

    assert linet._website_button_label("https://example.com") == "打開官網"
    assert linet._website_button_label("") == "打開官網"

    print("RESULT=PASS: _website_button_label classifies common website URLs")


if __name__ == "__main__":
    main()

