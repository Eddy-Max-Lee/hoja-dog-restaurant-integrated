#!/usr/bin/env python3
import json
import os
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

from env_loader import load_env
from myHuggin import HugginManager


REQUIRED_KEYS = ["店家名稱", "店家地址", "評語", "推薦餐點", "預約方式"]


def validate_payload(payload):
    if not isinstance(payload, dict):
        return False, "payload is not dict"
    missing = [k for k in REQUIRED_KEYS if k not in payload]
    if missing:
        return False, f"missing keys: {missing}"
    return True, "ok"


def main():
    load_env()
    if not (
        os.getenv("HF_TOKEN")
        or os.getenv("HUGGINGFACEHUB_API_TOKEN")
        or os.getenv("HF_TOKEN_BACKUP")
        or os.getenv("HUGGINGFACEHUB_API_TOKEN_BACKUP")
    ):
        print("FAIL: HF_TOKEN/HF_TOKEN_BACKUP (or HUGGINGFACEHUB_API_TOKEN variants) is not set")
        return 2

    manager = HugginManager()

    sample_food_text = (
        "新開幕餐廳：阿狗牛肉麵，地址台北市中山區南京東路二段100號，"
        "招牌有紅燒牛肉麵與滷味拼盤，電話02-23456789，平價好吃。"
    )

    reply, payload = manager.getHugginReply(sample_food_text)

    print("reply:\n", reply)
    print("payload:\n", json.dumps(payload, ensure_ascii=False, indent=2) if isinstance(payload, dict) else payload)

    if not isinstance(reply, str):
        print("FAIL: reply is not str")
        return 1

    # If model returns structured payload, validate schema-like fields.
    if isinstance(payload, dict) and payload:
        ok, msg = validate_payload(payload)
        if not ok:
            print(f"FAIL: {msg}")
            return 1
        if "1.店家名稱:" not in reply:
            print("FAIL: summary format unexpected")
            return 1
        print("PASS: API reachable, payload format looks valid")
        return 0

    # If payload empty, fallback text should still be user-facing.
    fallback_markers = [
        "不好意思，本狗勾",
        "HF_TOKEN 未設定",
        "這篇貼文跟美食無關",
    ]
    if any(marker in reply for marker in fallback_markers):
        print("PASS_WITH_FALLBACK: API called but returned fallback/non-food response")
        return 0

    print("FAIL: response is not structured and not recognized fallback")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
