# FoodCall Taiwan MCP 部署紀錄

2026-12-18 UTC，第一階段 Mock 已部署在 `/code/hoja_dog_integrated/mcp/foodcall-mcp`。主機未安裝 Docker，為避免容器安裝對主機網路及既有服務造成影響，本階段使用 [獨立 systemd 服務](deploy/foodcall-mcp.service) 和專案內的 Python 3.12.16 虛擬環境。Docker 映像建置尚待具有 Docker 的環境驗證。

- 服務 `foodcall-mcp.service` 為 `active (running)` 且開機自動啟動。Streamable HTTP MCP 位於 `http://127.0.0.1:8790/mcp`，健康檢查位於 `http://127.0.0.1:8790/health`。
- 服務只綁定 IPv4 loopback，由獨立的動態帳號執行。Mock unit 固定 `PROVIDER=mock` 和 `ENABLE_REAL_ORDERS=false`，排除 Twilio 和 OAuth 憑證環境變數，IP 存取限於 loopback。
- `.env` 及 SQLite 檔案權限均為 `0600`。SQLite 存放於 `/var/lib/foodcall-mcp/foodcall.sqlite3`。觀測到服務約使用 48 MiB RAM，專案 Python 執行環境約占 142 MiB 磁碟。
- 部署前後 `panoviz.xyz`、`twtools.xyz` 均從既有本機 Nginx 的 TLS 入口回傳 HTTP 200。檢查的原有應用與 Bot 監聽埠維持原 PID。
- 單元測試 12/12 通過。健康檢查回傳 `{"ok":true}`。MCP SDK smoke test 通過 initialize、list、capabilities、prepare、start 與 get，得到 `mock_completed`、`simulated_only` 及 `real_call_attempted=false`。無 token 或錯誤 token 的 MCP 請求得到 401，Mock 下的 Voice/Status webhook 請求均得到 403。SQLite 只有 Mock 紀錄，無承運商 SID 或送出時間。

在部署目錄重跑測試時，MCP token 只傳給測試程序。

```bash
.venv/bin/python -m unittest discover -s tests -v
curl -fsS http://127.0.0.1:8790/health
MCP_TOKEN="$(sed -n 's/^MCP_TOKEN=//p' .env)" .venv/bin/python tests/smoke_mcp.py
```

## Codex 本機連線設定草案

待核准後加入 Codex 設定。`FOODCALL_MCP_TOKEN` 由啟動 Codex 的 shell 提供。

```toml
[mcp_servers.foodcall]
url = "http://127.0.0.1:8790/mcp"
bearer_token_env_var = "FOODCALL_MCP_TOKEN"
```

[Codex MCP 設定文件](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

## HTTPS 與第二階段

建議使用 `foodcall.panoviz.xyz`。該名稱目前無 A/AAAA 記錄，現有 `panoviz.xyz` 憑證涵蓋主網域與 `www`。新增獨立 DNS 記錄及 TLS 憑證後，可採用 [Nginx 站台草案](deploy/foodcall.panoviz.xyz.conf.proposed) 或 [設定差異](deploy/foodcall-nginx.patch)。草案已用臨時憑證在獨立 Nginx 設定通過 `nginx -t`。DNS、TLS 及 Nginx 切換須經核准，部署當下應以正式憑證跑 `nginx -t` 再 reload。

使用者在 Twilio Console 準備可外撥的 Twilio 主叫號碼、開啟 Taiwan Voice Geographic Permissions，並確認帳戶可測的手機及費率。SID、Auth Token、主叫號碼和單一 `+8869…` 測試白名單應在 Linode 的 `.env` 設定。正式訂單維持關閉。獨立 HTTPS webhook 經核准且驗證完成後，透過單獨的 FoodCall 設定切換至 Twilio，並允許服務連線至 Twilio API。先準備測試計畫並展示號碼、費用和國語腳本。取得此次測試的明確授權後才執行一次撥號，再用 `get_call` 和 Twilio Console 核對接通及辨識。測試只詢問「聽得清楚」並記錄辨識結果。

[台灣語音指南](https://www.twilio.com/en-us/guidelines/tw/voice) · [地區權限](https://help.twilio.com/articles/223180228-International-Voice-Dialing-Geographic-Permissions-and-How-They-Work) · [台灣費率](https://www.twilio.com/en-us/voice/pricing/tw)

現有 Nginx 站台未發現可用的 OAuth issuer 設定。ChatGPT 遠端 MCP 接入須有工作區的自訂 MCP 權限和可信 IdP。由 IdP 註冊授權碼加 PKCE S256 的用戶端及工作區提供的 redirect URI。設定 `OAUTH_ISSUER`、`OAUTH_JWKS_URL`、唯一允許的 `OAUTH_SUBJECT` 和 `foodcall` scope，並讓 IdP 簽發 audience 為 `https://foodcall.panoviz.xyz/mcp` 的 RS256 access token。[ChatGPT MCP 設定文件](https://learn.chatgpt.com/docs/extend/mcp)

## 回退

用 `systemctl disable --now foodcall-mcp.service` 停止 Mock 並取消開機啟動。若第二階段已啟用 Nginx，停用 FoodCall 專用的 `sites-enabled` 連結，以 `nginx -t` 驗證後 reload。要回到 Mock，可重新安裝此目錄中的 Mock unit，執行 `systemctl daemon-reload` 後啟動服務。SQLite 和 `.env` 保留供復原。

## 第二階段執行紀錄

已安裝獨立的 FoodCall HTTP 站台及 ACME challenge 設定。預先測試 challenge 檔案可經 Nginx 讀取，普通 HTTP 的 `/mcp` 回傳 404。既有兩個 HTTPS 網站仍回傳 200，抽查的服務 PID 維持原值。FoodCall 的 `PUBLIC_BASE_URL` 已設為 `https://foodcall.panoviz.xyz`，本機 MCP smoke test 再次通過。以臨時憑證在獨立 Nginx 實例驗證 TLS 代理，健康檢查回傳 200、未驗證 MCP 回傳 401、Mock webhook 回傳 403，有效 token 可呼叫 `capabilities`。

Namecheap 需新增 A 記錄，Host 為 `foodcall`，Value 為 `139.162.85.29`。兩部權威 DNS 生效後，以 [HTTPS 啟用腳本](deploy/enable-foodcall-https.sh) 簽發專用憑證、啟用 FoodCall TLS 並驗證健康檢查及匿名 MCP 拒絕。HTTP-01 從獨立 webroot 提供驗證，既有 Certbot 定時器負責續期。若要退回 HTTP 驗證站台，將 [HTTP 設定](deploy/foodcall-http.conf) 安裝回 `/etc/nginx/sites-available/foodcall.panoviz.xyz`，以 `nginx -t` 通過後 reload。

Linode 到 `sip.zadarma.com:5061` 已完成 TLS 1.3 憑證驗證，SIP `OPTIONS` 收到 `200 OK`。後續需既有 Zadarma SIP 帳號才能驗證註冊，雙向媒體和台灣電信落地仍待驗證。Twilio Provider 保留在程式內，部署中的服務仍為 Mock。

## 公開 HTTPS 與單使用者 OAuth

Namecheap 兩部權威伺服器及 Cloudflare、Google 公開解析器均確認 `foodcall.panoviz.xyz → 139.162.85.29`。FoodCall 專用的 Let's Encrypt 憑證已安裝，現有憑證有效至 2027-03-18 UTC，自動續期由 Certbot 負責。公開 MCP 位於 `https://foodcall.panoviz.xyz/mcp`。

服務以 [FoodCall OAuth 模組](foodcall_oauth.py) 和 MCP SDK 的授權、換發處理器支援 authorization code + PKCE S256。Issuer 為 `https://foodcall.panoviz.xyz`，audience 為完整的 `/mcp` URL，scope 為 `foodcall`。唯一支援的客戶端為 ChatGPT 的正式 CIMD client，redirect URI 固定為 `https://chatgpt.com/connector_platform_oauth_redirect`。服務一次只允許單一擁有者授權，access token 有效一小時，到期後可重新登入。獨立的 [systemd 設定](deploy/foodcall-oauth-systemd.conf) 提供 OAuth 憑證，模型工具仍強制為 Mock，Twilio 環境變數仍排除。

在支援自訂 MCP 的 ChatGPT 工作區建立 FoodCall MCP 連線，填入 `https://foodcall.panoviz.xyz/mcp` 並選 OAuth。若設定介面要求客戶端註冊模式，選 CIMD，確認顯示的 callback 為上述 ChatGPT stable callback。進入 FoodCall 授權頁時，從自己的 Linode SSH 終端用 `sudo cat /etc/foodcall-mcp/oauth-owner-code` 讀取擁有者授權碼，填入 FoodCall 授權頁。只在 FoodCall 授權頁輸入授權碼。此工作階段從 Linode 以測試客戶端驗證協定與工具，工作區內的登入由擁有者完成。[OpenAI OAuth 接入文件](https://developers.openai.com/plugins/build/auth)

```text
請用 FoodCall MCP 呼叫 capabilities，確認 provider 是 mock 且正式訂單關閉。
接著用範例資料執行 prepare_call、start_call 和 get_call，回報是否為 mock_completed。
若 provider 不是 mock，請停止；這次僅授權模擬，不授權真實撥號。
```

[OAuth 自動測試](tests/smoke_oauth.py) 從公開 HTTPS 驗證 discovery、同意頁、錯誤的 redirect/resource/PKCE、一次性 code 與 MCP 的完整 Mock 流程。執行 `.venv/bin/python tests/smoke_oauth.py` 可重測。停用 OAuth 時只移除 FoodCall 的 `/etc/systemd/system/foodcall-mcp.service.d/20-oauth.conf`，重新載入 systemd 並重啟 FoodCall；MCP 仍可用原本的 bearer token 驗證。簽章金鑰與擁有者授權碼存放於 `/etc/foodcall-mcp`，權限 0600。

2026-12-18 已通過 FoodCall 專用憑證的 Certbot 續期演練。公開 HTTPS 驗證另確認，帶有錯誤 issuer、audience、subject、scope 或已過期的簽名 token 都回傳 401。既有網站最後檢查均回傳 200，抽查的網站及 Bot 主程序 PID 與部署前相同。

## Chrome OAuth 表單回歸測試

授權頁原先使用 `Referrer-Policy: no-referrer`，Chrome 的原生表單 POST 因此送出 `Origin: null`，即使有效的授權 Cookie 已附帶，仍會被後端拒絕。授權表單頁改用 `same-origin`，CSP 的 `form-action` 允許本站及已登記的 ChatGPT callback。其他 OAuth 回應維持 `no-referrer`。後端仍要求 Origin 精確相符，並比對短效表單識別碼、安全 Cookie 和伺服器端的一次性交易。

使用具 Playwright 與 Chrome 的 Python 執行 `python3 tests/smoke_oauth_browser.py`。測試以 Chrome 在公開 HTTPS 送出表單，攔截 ChatGPT callback 以驗證實際導向，再交換 access token 並跑 Mock MCP。無效或缺少 Origin 和缺少 Cookie 的負向案例由 `tests/smoke_oauth.py` 驗證。

## Zadarma 真實電話測試準備

FoodCall 的 `.env` 已加入唯一指定測試手機。正式訂餐維持 `ENABLE_REAL_ORDERS=false`，正式白名單空白。可確認的真實電話計畫才可送出，所有真實電話都需要綁定 plan ID 的一次性操作者核准碼，`confirm=true` 單獨使用不足以授權。服務目前仍強制 Mock。

用自己的 Linode SSH 終端執行 `sudoedit /etc/foodcall-mcp/zadarma-sip.env`。到 Zadarma 的 **Settings → SIP Connection** 取得 SIP login 和 SIP password，分別填入 `ZADARMA_SIP_LOGIN` 與 `ZADARMA_SIP_PASSWORD`。該檔已建立為 root 專用的 0600。這兩個欄位使用 SIP 帳號資訊，請勿將憑證貼到聊天。填妥後回報設定完成。

[PJSIP 設定草案](deploy/zadarma-pjsip.conf.example) 已在無對外網路的暫時 Asterisk 實例載入，確認 TLS 註冊物件、A-law/µ-law、SDES-SRTP、RFC4733 和空的來電 context。使用的是本機假註冊目標，未驗證 Zadarma 帳號註冊、雙向語音或 MCP 到 SIP 的送出功能。正式部署待取得憑證、完成註冊、串接 MCP 與測試語音後再啟用。現有 OAuth 授權頁及 MCP 入點持續服務 Mock。

[Zadarma Asterisk PJSIP 設定](https://zadarma.com/en/support/instructions/asteriskpjsip/)
