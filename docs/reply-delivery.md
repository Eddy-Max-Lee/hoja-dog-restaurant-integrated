單連結 Reply 優先（預設關閉）
================================

只涵蓋私聊單一連結。群組、批次連結、圖片 OCR 和延後的深度分析維持既有流程。
圖卡產生、摘要、收藏與其他按鈕不變。背景工作繼續執行，Webhook 不等待結果。

在共用 .env 設定並重啟 hoja_recorder 後生效：

```
HOJA_URL_REPLY_ENABLED=1
HOJA_URL_REPLY_USERS=指定測試帳號的LINE用戶ID
HOJA_URL_REPLY_WINDOW_SECONDS=40
HOJA_URL_LOADING_ENABLED=1
```

HOJA_URL_REPLY_USERS 留空代表全部私聊用戶；建議先限定測試帳號。
門檻以進入事件處理的 monotonic 時間計算，上限 45 秒。
門檻只決定送出方式，不中止處理。結果超時直接 Push，未超時嘗試 Reply。
明確的 Invalid reply token 錯誤才自動轉 Push。Reply 網路逾時或伺服器錯誤可能
已經送達，記錄 reply_uncertain 而不立即重送；這類事件需要人工查看送出稽核紀錄。
圖卡格式遭拒則記錄 reply_rejected，不以 Push 重送相同內容。
新流程最多一次發送 5 個訊息物件；現有多次 Push helper 不變。

啟用時會建立 hoja_url_delivery 表，以事件 ID 原子取得工作，避免多 worker 或
Webhook 重送重複解析。表內只有事件 ID、狀態、更新時間，沒有 Reply Token。
Token 只留在背景工作記憶體中。狀態及耗時也輸出到服務日誌。
processing 停滯可能代表程序被重啟：現有 daemon thread 並非持久化工作佇列，
本版不自動重跑不確定的工作。部署前避免中斷仍在處理的請求。
資料庫無法取得 claim 時沿用既有錯誤回覆，不啟動解析。
載入動畫是獨立背景呼叫，失敗不影響解析及送出。

回復：設定 HOJA_URL_REPLY_ENABLED=0，重啟 hoja_recorder。
已啟動的工作保留其送出策略；新事件恢復既有 Push 行為。
2026-12-22 已啟用全部私聊單連結，Reply 門檻 40 秒，載入動畫開啟。
自動驗證不會呼叫 LINE 發送 API；實際送達結果由正式流量的稽核及狀態紀錄確認。
