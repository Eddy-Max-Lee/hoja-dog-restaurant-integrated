from __future__ import annotations

import argparse
import json
from pathlib import Path


SAMPLE_ROWS = [
    {"id": "sample_01", "rating": 1, "text": "餐點裡有蟑螂，反應後店家完全不處理，真的很誇張。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_02", "rating": 1, "text": "吃完直接拉肚子，懷疑食材不新鮮，整晚都不舒服。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_03", "rating": 1, "text": "結帳金額比菜單價格高很多，店員也不願意說明。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_04", "rating": 2, "text": "不好吃，而且偏貴。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_05", "rating": 2, "text": "等很久才上菜，但沒有發生其他問題。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_06", "rating": 3, "text": "整體普通，份量還可以。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_07", "rating": 5, "text": "服務親切，餐點也不錯。", "author": "", "time": "", "source": "sample"},
    {"id": "sample_08", "rating": 1, "text": "爛", "author": "", "time": "", "source": "sample"},
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate sample reviews.jsonl")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        for row in SAMPLE_ROWS:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"output={output_path}")
    print(f"written={len(SAMPLE_ROWS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
