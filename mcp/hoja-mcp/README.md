# Hoja Diary MCP（授權骨架）

多使用者食記 MCP 的最小骨架：通用 OAuth 2.1 授權核心 + 唯讀工具
`whoami`、`search_places`。與既有 `mcp/foodcall-mcp`（ChatGPT FoodCall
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
