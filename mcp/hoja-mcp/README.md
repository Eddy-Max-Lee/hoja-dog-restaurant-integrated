# Hoja Diary MCP（授權骨架）

多使用者食記 MCP：通用 OAuth 2.1 授權核心 + 工具 `whoami`、
`search_places`、`report_place_status`（需 `diary:write`）。與既有 `mcp/foodcall-mcp`（ChatGPT FoodCall
電話訂餐，單使用者）分開 endpoint/resource/scope，token audience 隔離。

## 檔案

- `hoja_auth.py`：授權核心（client registry CIMD+DCR、同意頁、PKCE、
  refresh 輪換/撤銷、Store 介面 + SQLite 實作、TokenVerifier）。
- `hoja_mcp.py`：食記 MCP app 工廠；`build_repository_from_env()` 依環境
  選生產 repository 或標示清楚的 mock，搜尋結果帶 `data_source`。
- `place_repository.py`：生產 `PostgresPlaceRepository`，讀既有食記
  PostgreSQL（`hoja_notebooks` 權限範圍內的個人／群組食記；v1 legacy
  review table、v2 正規化表比照 web 的 cutover 開關）。
- `tests/test_hoja_auth.py`：授權流程測試。
- `tests/smoke_mcp.py`：真實 Streamable HTTP client smoke。

## 本地驗證

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python tests/smoke_mcp.py
```

## 生產接線（待人類決定，骨架未接）

1. 簽章金鑰注入（比照 FoodCall systemd credentials）。
2. authenticator 用 `web_session.make_web_session_authenticator(FLASK_SECRET_KEY)`
   讀 web 的 `foodiedog_session` cookie（`session["line_user_id"]`），
   secret 必須與 web 共用同一份；`AuthConfig.login_url` 設
   `https://twtools.xyz/u/redirect`，未登入的同意頁會自動跳 LINE 登入、
   登入後帶回 `/oauth/consent`。用戶入口是帳號頁的「加入 Muse」按鈕。
3. `PlaceRepository` 用 `build_repository_from_env()`：設定 `DATABASE_URL`
   或 web 既有的 `POSTGRES_DB/USER/PASSWORD/HOST/PORT` 即讀真實食記；
   未設定時退回 mock 並在 log 警告、結果 `data_source=mock`。
   `Store` 的 PostgreSQL 實作仍待接。
4. 網域、TLS、Nginx location、systemd 服務。

完整計劃見 `docs/muse-mcp-integration-plan.md`。

## 倒店過濾與呈現指導

- 營業狀態存在 overlay 表 `hoja_place_status`（以正規化店名+地址為 key，
  涵蓋 v1/v2 食記、多本食記副本共用一份狀態），稽核在
  `hoja_place_status_reports`。部署時依序跑
  `migrations/001_place_business_status.sql` 與
  `migrations/002_seed_miyudomi_closed.sql`（米與多蜜東興店歇業種子）；
  未跑 migration 時所有店家視為 `unknown`、不排除任何店，
  `report_place_status` 第一次寫入時也會自動建表。
- `search_places` 預設排除 `permanently_closed`
  （`include_closed=true` 才列出），被排除的店在 `excluded_closed`
  附證據與替代分店；回傳的 `presentation` 區塊指導 Muse 列出
  店名/地址/招牌菜/心得/原始貼文、不列內部欄位、狀態未知或過舊時
  推薦前先查證、查證到歇業用 `report_place_status` 回報。
- 防誤報：單一歇業回報只進 `reported_closed`；食記擁有者
  `confirm=true` 或第二位不同使用者回報後才正式排除。封存不刪食記，
  恢復營業可由擁有者回報 `open` 復原。
