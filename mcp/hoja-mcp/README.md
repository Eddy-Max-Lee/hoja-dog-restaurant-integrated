# Hoja Diary MCP（授權骨架）

多使用者食記 MCP 的最小骨架：通用 OAuth 2.1 授權核心 + 唯讀工具
`whoami`、`search_places`。與既有 `mcp/foodcall-mcp`（ChatGPT FoodCall
電話訂餐，單使用者）分開 endpoint/resource/scope，token audience 隔離。

## 檔案

- `hoja_auth.py`：授權核心（client registry CIMD+DCR、同意頁、PKCE、
  refresh 輪換/撤銷、Store 介面 + SQLite 實作、TokenVerifier）。
- `hoja_mcp.py`：食記 MCP app 工廠；資料層 `PlaceRepository` 介面，
  `InMemoryPlaceRepository` 為本地 mock，生產須注入 PostgreSQL 實作。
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
2. authenticator 接 web 的 LINE Login／Google 登入 session。
3. `Store` 與 `PlaceRepository` 的 PostgreSQL 實作。
4. 網域、TLS、Nginx location、systemd 服務。

完整計劃見 `docs/muse-mcp-integration-plan.md`。
