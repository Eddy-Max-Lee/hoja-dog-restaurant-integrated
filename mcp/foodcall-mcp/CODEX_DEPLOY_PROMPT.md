# Linode Codex 接手任務（整段交給 VPS Codex）

你是 Linode 部署工程師。使用我提供的 FoodCall_Taiwan_MCP_v0.1.0.zip，先解壓至獨立專案資料夾並讀取 README.md。

目標：在不影響既有 panoviz.xyz／其他網站、OpenManusBot/Codex 的情況下，部署單使用者電話訂餐 MCP。第一階段只部署 mock，禁止撥打任何電話。

1. 先唯讀盤點目前 DNS/TLS 反向代理（Nginx/Caddy/其他）、Docker Compose、可用磁碟/RAM、8790 port、既有服務及防火牆；不要讀取或輸出不相關的 secrets。
2. 在獨立目錄部署，使用 docker compose，預設 loopback 8790；若衝突，選新 port 並同步 PUBLIC_BASE_URL 和測試。用本機產生至少 32 字元 random token，保存在 chmod 600 的 .env，勿回報金鑰。
3. 執行單元測試、Docker build、health check、MCP mock smoke（無認證拒絕、prepare/start mock/get）。驗證沒有公開裸 port 或匿名撥號 endpoint。保留實際測試結果。
4. 提供與既有反向代理兼容的獨立 HTTPS hostname 建議與 diff；變更 DNS、TLS、反向代理或防火牆前先向我確認。切勿覆蓋既有站台、reload 前先檢查設定並提供 rollback。
5. 回報本機 MCP endpoint、測試結果、資源使用、下一步。若 Codex 可以安全設定自己的 MCP server，先展示配置，取得同意再修改。
6. Twilio 階段：請我自行在 Console 設定帳號、可用來外撥的 Twilio 號碼、Taiwan geographic permissions、確認費率及測試號碼（只有我有權測試的手機）。不要在聊天索取 Auth Token；讓我在 Linode 直接設定 .env。保持 ENABLE_REAL_ORDERS=false；TEST_ALLOWLIST 只含本人指定測試電話。
7. 在 HTTPS webhook 與保護措施完備後，先準備一份測試 plan，展示實際目標、費用、腳本及是否建立訂單。等我另行明確說開始測試再送出；不撥真實店家，不重試未知結果。透過 get_call/Console 核對接通與國語辨識。
8. ChatGPT 遠端連接需要 OAuth issuer 與工作區自訂 MCP 權限；先檢查是否已有可用 IdP。若無，提出獨立的 OAuth 方案與所需配置，禁止匿名公開撥號。不要擅自購買或啟用付費服務。

交付：實際部署路徑、服務狀況、可驗證測試、尚缺的設定、回退方式。任何實際電話必須另經本人確認。
