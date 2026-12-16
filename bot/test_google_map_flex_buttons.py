#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

import linet


def main():
    phone, website = linet._extract_contact_parts(
        "電話: 02-1234-5678；訂位網站: https://inline.app/booking/-Nabc123"
    )
    assert phone == "02-1234-5678"
    assert website == "https://inline.app/booking/-Nabc123"

    flex = linet._build_google_map_flex(
        "https://maps.example.com/go",
        "測試店家",
        website=website,
        food_journal_url="https://twtools.xyz/u/details?location_id=abc123",
    )
    contents = flex.contents.as_json_dict()
    buttons = [item for item in contents["body"]["contents"] if item["type"] == "button"]

    assert buttons[0]["action"]["label"] == "在 Google 地圖打開"
    assert buttons[1]["action"]["label"] == "詳細資訊"
    assert buttons[1]["action"]["uri"] == "https://twtools.xyz/u/details?location_id=abc123"
    assert buttons[2]["action"]["label"] == "打開inline"
    assert buttons[2]["action"]["uri"] == "https://inline.app/booking/-Nabc123"

    print("RESULT=PASS: google map flex uses tanchigou detail link and inline booking url")


if __name__ == "__main__":
    main()
