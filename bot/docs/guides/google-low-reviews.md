# Google Maps 低分評論工具

[← 回到貪吃狗介紹](../../README.md)

以下為開發與研究工具的操作說明；所有指令均在專案根目錄執行。

## 接入 `bad_super.py`

這不是 Google 官方 API。

請只用於自家店、授權店家或小規模研究 PoC。

安裝 `google-reviews-scraper-pro`：

```bash
git clone https://github.com/georgekhananaev/google-reviews-scraper-pro.git
cd google-reviews-scraper-pro
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

執行完整 pipeline：

```bash
python3 scripts/run_google_low_reviews_pipeline.py \
  --target "Google Maps URL" \
  --scraper-dir ./google-reviews-scraper-pro \
  --max-reviews 50 \
  --sort lowest \
  --output-dir ./super_bad_runs/demo
```

如果已經有 `google_reviews.json`：

```bash
python3 scripts/convert_grsp_to_jsonl.py \
  --input google_reviews.json \
  --output reviews.jsonl \
  --anonymize-author

python3 bad_super.py \
  --reviews-jsonl reviews.jsonl \
  --output-dir ./bad_super_output
```

測試 sample：

```bash
python3 scripts/make_sample_reviews.py --output sample_reviews.jsonl

python3 bad_super.py \
  --reviews-jsonl sample_reviews.jsonl \
  --dry-run
```

已知限制：

- scraper 依賴 Google Maps 前端 DOM，Google 改版可能失效。
- scraper 不等於 Google 官方 API。
- 官方 Google Places API 不能抓完整評論，只能取得有限評論。
- 若要正式產品化，優先使用店家授權資料、Google Business Profile API、外送平台後台匯出或使用者自願提供資料。
