# FoodCall Taiwan MCP v0.1.0
單使用者、Linode Docker 部署原型。預設 **mock**、不撥號；第一階段只開測試電話，正式訂餐需額外開關、門市白名單和一次性核准碼。

## 架構與選擇
ChatGPT / Codex / Muse → HTTPS Streamable HTTP MCP → Python FastMCP + SQLite → Twilio Programmable Voice → +886 手機／市話。Twilio 的 Gather/Say 負責辨識與台灣國語語音；伺服器負責固定流程與限制。
這是低成本的固定問答版本，不使用 OpenAI API、不額外消耗 LLM API token、不需 GPU。並非自由對話的 Realtime 語音 Agent；不會自行選替代商品。Twilio 會收取電話、語音辨識及可能的 TTS 費用，與飲料預算分開。實際 carrier、STT、TTS 與 OAuth 尚未實機驗證。

## 檔案
- foodcall.py：MCP、資料庫、Twilio API、簽名檢查、電話對話流程。
- compose.yaml / Dockerfile：隔離容器、只監聽主機 127.0.0.1:8790；持久化 SQLite。
- .env.example：設定範本，沒有任何金鑰、真實號碼。
- tests/test_foodcall.py：單元測試。
- tests/smoke_mcp.py：真實 MCP 協定的本機 mock smoke test。
- CODEX_DEPLOY_PROMPT.md：Linode 上 Codex 的部署接手指令。

## 1. 先在 Linode 做 mock 測試
將 ZIP 上傳至 Linode，解壓縮至獨立資料夾，切勿覆蓋既有網站、代理服務或 Codex 設定。

```bash
cd foodcall-mcp
cp -n .env.example .env
chmod 600 .env
# 產生隨機 MCP_TOKEN，填入 .env（若已有設定請勿覆蓋）
openssl rand -hex 32
# 確認 PROVIDER=mock / ENABLE_REAL_ORDERS=false 
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8790/health
```

以 Python 3.12 的虛擬環境執行測試（不會打電話）：
```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
# 貼入自家 .env 中的 mock token 到本地隱藏輸入，不要輸出至任何聊天
read -rs MCP_TOKEN; export MCP_TOKEN; echo
python tests/smoke_mcp.py
unset MCP_TOKEN
```

可用 Codex MCP 自訂 HTTP server 設定（不要把 token 寫入 repo）：
```toml
[mcp_servers.foodcall]
url = "http://127.0.0.1:8790/mcp"
bearer_token_env_var = "FOODCALL_MCP_TOKEN"
```
Codex 執行前在同一登入 shell 安全設定環境變數 FOODCALL_MCP_TOKEN；實際客戶端版本的欄位名稱請核對 Codex 文件。
如果你的 Codex 在不同機器上，改用 HTTPS + bearer token；勿以明文 HTTP 跨網路傳送 token。

## 2. 測試 Twilio 真實電話前（由使用者確認）
1. 在 Twilio Console 建立/使用帳戶，設定 Programmable Voice，取得可供外撥的 Twilio 號碼、Account SID、Auth Token。付費帳戶或試用帳戶限制請以 Console 為準，trial 可能只能撥已驗證號碼。
2. Voice Geographic Permissions 開啟 Taiwan，檢查 +886 的帳號路由和實際費率。台灣驗證 caller ID 不適合作為台灣外撥顯示號碼；使用 Twilio 支援的主叫號碼。官方指南並非成功接通保證。
3. 使用既有反向代理為獨立子網域提供 HTTPS（例如 foodcall.<你的網域>）。DNS/TLS、現行 Nginx/Caddy 規則由 Linode Codex 先盤點，不直接覆蓋或重啟既有服務。反向代理將 /mcp、/voice/*、/status/*、/.well-known/*、/health 轉發至 127.0.0.1:8790，保留 Host 與 URL，避免路徑改寫/額外斜線；Webhooks 使用 exact public URL 驗證簽名。限制 HTTP body 和併發，關閉 access logs 中任何 Authorization 或語音內容。不要裸露 8790 。
4. 編輯 .env（不要 commit）：PROVIDER=twilio、PUBLIC_BASE_URL=https://實際子網域（無末尾斜線）、TWILIO_ACCOUNT_SID、TWILIO_AUTH_TOKEN、TWILIO_FROM。只將你有權測試的號碼填入 TEST_ALLOWLIST （E.164：09xxxxxxxx → +8869xxxxxxxx）；保持 ENABLE_REAL_ORDERS=false、ORDER_ALLOWLIST 空白。
5. docker compose up -d --force-recreate，確認 health 及 capabilities；別再用 mock smoke 腳本對 live 跑。以 authorized test 計畫執行前先確認號碼與費用，等待使用者明確指示。
6. 測試模式只會說明是測試並要求對方回覆「聽得清楚」；不會成立訂單。MCP get_call 查實際 carrier state。trial GEO 錯誤時檢查 Console，切勿反覆撥號。

## 3. MCP 工具
| 工具 | 功能 |
|---|---|
| capabilities | 驗證 mock/live、設定與真實訂單開關 |
| prepare_call | 準備訂餐/測試資料，回傳 plan_id；絕不撥號 |
| start_call | 使用明確授權，只送出一次；mode=test 不訂餐 |
| get_call | 查 carrier 狀態、文字辨識、門市回覆與不確定結果 |

prepare_call 範例（日期須換成實際未來台北時間；實際號碼請由使用者提供）：
```json
{
  "mode":"test","phone":"0912345678","store":"測試","item":"草莓奶昔可爾必思粉粿",
  "quantity":1,"sweetness":"無糖","ice":"少冰","accept_fixed":true,
  "pickup_at":"2026-12-18T18:30:00+08:00","budget_ntd":100,"unit_price_ntd":99,
  "pickup_name":""
}
```
發送前向本人顯示全部資料＋是否測試。明確同意後 start_call(plan_id, confirm=true)；每個 plan 10 分鐘有效。
- 實際門市訂單只有 ENABLE_REAL_ORDERS=true 且目標在 ORDER_ALLOWLIST 時才可能撥出。
- 要正式下單還需在 Linode 由本人核准：`docker compose exec app python foodcall.py approve <PLAN_ID>`。將一次性核准碼交給已登入且可信的 MCP 客戶端；不可公用、記錄在聊天或交給陌生人；必要時由本人操作本地 Codex。
- 通話限制：每天最多 5 次 live、每次 180 秒、一個進行中電話、同 plan 不重送。送出結果未知必須到 Twilio Console 人工查核，不能直接重試。
- 正式流程：查詢有貨 → 甜度/冰量 → 固定比例備援（如獲准）→ 實價 ≤ 預算 → 取餐時間 → 才發出正式訂單。遇不明確回答會退出；最後只有明確接單回覆才標示 store_reported_accepted（依語音辨識，不等於人工驗收）。若已發出訂單但回覆不明，需人工查證，勿自動重訂。此版不處理姓名/電話之外的複雜追加需求、付款或加購，不傳個人手機給商家。

## 4. ChatGPT 私有 Plugin / MCP 接入
此原型包含 bearer authentication、OAuth protected-resource discovery 及外部 OAuth JWT 驗證；**不含自建 OAuth authorization server**。對 ChatGPT 的正式遠端接入建議在既有可信 OIDC/OAuth 服務配置授權碼+PKCE S256、正確 audience、scope、redirect URI（以 ChatGPT 管理頁面顯示為準）。
.env 設定 OAUTH_ISSUER (HTTPS issuer)、OAUTH_JWKS_URL、OAUTH_SUBJECT (唯一允許的使用者 subject)、OAUTH_SCOPE；JWT 須 RS256、audience = 完整 HTTPS /mcp URL、scope foodcall、有效 exp/iss/sub。此版為單使用者，不適合多租戶公開上架。
ChatGPT Team/Business 工作區如允許自訂 MCP，從 Developer mode／自訂 plugin 建立，使用 HTTPS /mcp 及 OAuth。若工作區不許、OAuth 尚未配置，先用 Linode 本地 Codex 測試。**切勿為方便而將撥號 MCP 設定為無需驗證。** Notion 由 ChatGPT 既有 Notion connector 讀取，不需要在此 MCP 儲存 Notion API token。只有經本人同意才更新 Notion 訂餐結果，且不得把模擬寫成實際完成。

## 5. 後續改善
- 用 Twilio Media Streams + 專用即時語音模型替換固定問答，或台灣 SIP trunk，評估語音延遲、費率、口音、錯誤訂單。
- 強化 parser（目前保守辨識常見價格，辨識不明就停止）、正確處理店家姓名需求及打斷；直播驗證，不直接公開上架。
- 正式多使用者需獨立租戶與授權、DB migrations、記錄保留/刪除、告知語音轉文字、監控限額與管理介面。此版保存文字辨識結果，未開啟音訊錄音；SQLite 持久保存，請定期清理、限制 VPS 存取權限與備份。若真實電話未知狀態，人工核對後由管理者修正資料庫，勿自動清除 active lock。
- 依賴版本範圍已測試本地 mcp 1.29.0、httpx 0.28.1；Docker build、Twilio 真實接通與 ChatGPT OAuth 連接尚待 Linode 驗證。

## 官方參考
- Taiwan Voice: https://www.twilio.com/en-us/guidelines/tw/voice
- Twilio call API: https://www.twilio.com/docs/voice/api/call-resource
- TTS: https://www.twilio.com/docs/voice/twiml/say/text-speech
- Speech Gather: https://www.twilio.com/docs/voice/twiml/gather
- Webhook signatures: https://www.twilio.com/docs/usage/security
- Python MCP: https://github.com/modelcontextprotocol/python-sdk
- ChatGPT custom MCP: https://developers.openai.com/api/docs/guides/custom-mcp-server
- OAuth: https://developers.openai.com/plugins/build/auth
