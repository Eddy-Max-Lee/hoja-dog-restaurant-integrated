# 貪吃狗 Hoja × Muse MCP 串接修改計劃

狀態：本地骨架已實作並驗證；尚未寫入 GitHub、尚未部署、未碰生產環境。
目標 repo：`Eddy-Max-Lee/hoja-dog-restaurant-integrated`

## 1. 現況（已查證）

- Repo 含 `bot/`（LINE 機器人）、`web/`（Flask 網頁食記、LINE Login／Google 登入、PostgreSQL）、`mcp/foodcall-mcp/`。
- 既有 MCP 是 **FoodCall 電話訂餐**，不是食記：FastMCP Streamable HTTP、SQLite、Twilio，工具 `capabilities` / `prepare_call` / `start_call` / `get_call`，預設 mock、不撥號。
- 既有授權（`foodcall_oauth.py`）是自建單一擁有者 OAuth：寫死 ChatGPT CIMD client（`https://chatgpt.com/oauth/client.json`）與 callback、owner code 同意頁、PKCE S256、resource/audience/scope 驗證、RS256 JWT（1 小時）、無 refresh token、pending/codes 在記憶體。
- `DEPLOYMENT.md` 記載 FoodCall 已有獨立 HTTPS 站台與 ChatGPT OAuth 接入方式；本計劃不更動其部署與設定。

## 2. 差距

| 面向 | 現況 | Muse 多使用者食記需要 |
|---|---|---|
| Client | 寫死 ChatGPT 一個 | Client registry：預註冊、CIMD、Dynamic Client Registration |
| 身分 | 單一 owner code / subject | 同意頁接 web 既有 LINE/Google 登入 session，subject 綁 Hoja 使用者 |
| Scope | 單一 `foodcall` | `diary:read` / `diary:write` / `group:share`，與 `foodcall` 隔離 |
| Token 生命週期 | 1 小時、無 refresh | Refresh token 輪換、重用偵測、撤銷 |
| 持久化 | 記憶體 dict | PostgreSQL（介面先行，本地以 SQLite 實作驗證） |
| Resource | 只有 FoodCall `/mcp` | 食記 MCP 獨立 endpoint/resource；audience 隔離，食記 token 不可撥電話 |

## 3. 目標架構

- **Hoja** 負責共享儲存、去重（Google Place ID）、LINE bot／LINE 群整合、網頁地圖、推播。
- **每位成員自己的 Muse** 負責解析貼文與個人化推理，透過食記 MCP 把結構化結果交給 Hoja；用量算各自的，不吃服務擁有者的 Muse 用量。
- **授權核心共用、resource 分離**：同一套 OAuth 核心程式碼，FoodCall 與食記是不同 resource/audience/scope；ChatGPT client 預註冊且僅限 FoodCall resource。
- Muse 自訂連接器以 OAuth 2.0 authorization code 連接（可帶 registration_url 動態註冊、resource 參數）；authorize/token endpoint 在同一 issuer domain。MCP 規格要求 protected resource metadata、PKCE、resource indicator，本骨架皆已實作。

## 4. 授權設計（已實作骨架：`mcp/hoja-mcp/hoja_auth.py`）

- Discovery：`/.well-known/oauth-authorization-server`、`/.well-known/oauth-protected-resource<path>`、`/oauth/jwks`。
- Client registry：預註冊（ChatGPT，限 FoodCall）、CIMD（抓取並驗證 metadata 的 client_id 與 https redirect_uris）、DCR（`POST /oauth/register`，僅 public client）。
- 同意頁：身分由注入的 authenticator 提供；生產環境接 web 的 LINE/Google 登入 session（**待人類決定接法**，骨架以介面標示，不假裝已接上）。同意頁顯示 subject 與 scopes，沿用既有 CSP/cookie/origin 防護模式。
- Token：RS256 JWT，claims 含 iss/aud/sub/scope/client_id/jti；access 1 小時。
- Refresh token：雜湊儲存、每次使用輪換、舊 token 重用即撤銷整個 family、30 天效期。
- 撤銷：`POST /oauth/revoke`（refresh token 撤銷 + access token jti denylist）。
- 持久化：`Store` 介面 + SQLite 實作；生產改 PostgreSQL 實作同一介面（clients/pending/codes/refresh/denylist 五張表）。
- Resource server 驗證：`TokenVerifier` 檢查 audience、scope、exp、denylist；未授權回 401 並帶 `WWW-Authenticate: Bearer resource_metadata=..., scope=...`。

## 5. 工具清單

已實作（唯讀骨架，`mcp/hoja-mcp/hoja_mcp.py`）：

- `whoami`：回傳 subject、scopes、client_id。
- `search_places(query, limit)`：經 `PlaceRepository` 介面查詢；本地為明確標示的 mock 資料，生產注入 PostgreSQL 實作。

後續階段（未在本骨架實作）：`ingest_place`（diary:write）、`add_to_diary`、`record_visit`、`share_to_line_group`（group:share）、`create_vote`、`get_pending_tasks`（待處理任務箱）、resources（diary://、place://）與 prompts。

## 6. 遷移步驟

1. 本骨架以新目錄 `mcp/hoja-mcp/` 加入，不修改 `mcp/foodcall-mcp/` 任何檔案；ChatGPT FoodCall 行為不變。
2. 人類核准後開 PR 合併；部署食記 MCP 為獨立服務/endpoint（網域與憑證待人類決定），簽章金鑰以 systemd credentials 注入，比照 FoodCall 模式。
3. 實作 PostgreSQL `Store` 與 `PlaceRepository`，authenticator 接 web 登入 session。
4. 以一位測試使用者走完整旅程：LINE 開網站登入 → Muse 連接並授權 → `whoami`/`search_places` → 之後再開 `ingest_place` 與群組分享。
5. FoodCall 是否遷移到共用授權核心，另案評估；遷移前以既有 smoke_oauth 驗證 ChatGPT 流程不變。

## 7. 風險

- 授權面擴大：DCR/CIMD 需限制 redirect URI（https）、scope 上限與註冊速率，避免濫用註冊。
- 身分對應錯誤（LINE userId ↔ Hoja 帳號 ↔ Muse 授權）會導致看錯食記；同意頁必須顯示帳號與 scope，工具層再以 subject 過濾資料。
- LINE 推播額度：回覆免費、主動推播計則數，群組通知需節制。
- MCP server 不能主動喚醒 Muse；即時通知靠 LINE 推播，Muse 靠使用者開口或排程檢查任務箱。
- 寫入工具在 Muse 會跳核准卡；流程設計為一次核准完成整批。

## 8. 驗收標準

- 既有 FoodCall 單元測試全數通過（回歸）。
- 新授權測試：discovery、DCR 註冊、authorize→consent→token（PKCE）、code 一次性、audience 隔離（食記 token 不能用於 FoodCall）、refresh 輪換與重用撤銷、ChatGPT client 仍可授權 FoodCall 且不能取得食記 scope、未授權 MCP 回 401 帶 resource_metadata。
- MCP smoke：真實 Streamable HTTP client list-tools 並呼叫 `whoami`、`search_places` 成功。
- 生產驗收（待人類）：測試使用者完整旅程 + ChatGPT FoodCall 既有 smoke_oauth 在部署後仍通過。

## 9. 回滾方式

- 骨架為新增目錄，未改既有檔案；回滾即移除 `mcp/hoja-mcp/` 與其部署，FoodCall 與 bot/web 不受影響。
- 若已部署食記 MCP：停用其 systemd 服務與 Nginx location，撤銷已發 refresh token（denylist/清空 refresh 表），Muse 連接器端解除連接即可。
