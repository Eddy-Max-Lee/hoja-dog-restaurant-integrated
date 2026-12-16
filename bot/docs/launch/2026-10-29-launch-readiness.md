# 貪吃狗正式上架準備：待修清單與競品對照

**日期：** 2026-10-29
**範圍：** `hoja-ai-restaurant-recorder`（LINE bot）、`hoja_web_app`（食記網頁）
**競品：** 吃貨本人 I'm Foodie（LINE @imfoodie、imfoodie.tw）

## 1. 測試結果（2026-10-29）

| 項目 | 結果 |
|---|---|
| Bot 單元測試 | 377 通過、1 失敗、2 略過。失敗的是未追蹤的 `test_recommendation_focus.py`：推薦卡「打開食記」沒帶 `notebook_id`（功能做到一半） |
| 網頁單元測試 | 115 全部通過 |
| 線上服務 | `hoja_recorder`、`hoja_webapp`、nginx、快取清理 timer 都在跑；`/health/maps-key` 回 200 |
| 線上 log（近 14 天） | HuggingFace 402 額度用完 35 次、Gemini `API_KEY_INVALID` 15 次、agicto `invalid_json`/逾時 21 次、圖片訊息 `UnboundLocalError` |

## 2. 上架前待修清單

### P0：上架前一定要處理

| # | 問題 | 現況 | 處理 |
|---|---|---|---|
| 1 | **LLM 三條路全斷** | HF 沒額度（402）、Gemini key 無效、agicto 的 `gemini-3.8-flash` 是思考型模型：有 `max_tokens` 時 token 被推理吃光，JSON 被截斷；單次 11–12 秒，超過 `AGICTO_TIMEOUT_SECONDS=12` 就逾時。結果是分類、標籤、摘要都退回備用文字 | ✅ 程式已改：agicto 預設送出 `reasoning_effort=low`（可用 `AGICTO_REASONING_EFFORT` 或後台 `agicto_reasoning_effort` 調整，設 `off` 就不送）。**還沒部署。** ⬜ 建議到後台把模型換成 `gemini-3-flash-preview`（實測 3/3 成功、2.6–3.9 秒；`gemini-3.8-flash`+minimal 3 次裡有 1 次 JSON 壞掉）。⬜ HF 要儲值或從鏈上移除。⬜ 換掉 Gemini key |
| 2 | **使用者傳圖片會讓 bot 崩潰** | 1:1 聊天傳圖時，回完箴言後讀到未定義的 `reply` 崩潰，接著又用同一個 reply token 再回一次，觸發 LINE 400 | ✅ 已修並補回歸測試，**還沒部署** |
| 3 | 兩個 repo 有未提交的開發中程式 | Bot：Markdown 文件功能（staged）、`test_recommendation_focus.py`。網頁：`main.py` +246 行、`test_v2.html`、`markdown_doc.html`、3 個新測試 | ⬜ 凍結前要完成或先 stash，不要混著上線 |
| 4 | 1:1 傳圖片或貼圖時回覆箴言 | 「愚昧人若靜默不言…」對新用戶來說看起來像故障 | ⬜ 改成引導文字：「目前請貼 IG／TikTok／YouTube／Google Maps 連結，或直接打店名」 |
| 5 | 差評預警靠爬 Google 評論 | README 有寫明不是官方 API，違反 Google ToS | ⬜ 公開上架前改用官方 Places 評論、只對授權店家開放，或加上功能旗標預設關閉 |
| 6 | 法務與平台審核 | Google 綁定和匯出 Sheets 用到 OAuth，對外開放前 Google 要審核 consent screen；LINE 官方帳號需要隱私權政策 | ⬜ 隱私權政策、服務條款頁、OAuth 驗證 |

### P1：上架第一週內

| # | 問題 | 處理 |
|---|---|---|
| 7 | 多選卡片標題「偵測到多家餐廳」出現兩次 | ✅ 已修 |
| 8 | 多選卡片寫死「餐廳」，但現在已經支援景點／飯店 | ⬜ 改成「地點」，或依類型顯示；最好直接換成 §4-A 的輪播卡 |
| 9 | 定位回覆裡有寫死的 `twtools.xyz` 和無用的 `http://hojadaog.findbylocation:5000/` | ⬜ 改用設定檔裡的正式網域，刪掉死碼。網域會搬到 `https://twtools.xyz/platform/foodiedog`，做法見 `hoja_web_app/docs/superpowers/specs/2026-10-29-foodiedog-public-site-design.md` §5.2 |
| 10 | LINE SDK v2 已棄用（每次測試超過 1 萬個警告） | ⬜ 排程遷移到 `linebot.v3` |
| 11 | `2026-09-24-place-action-links-design.md` 還有 4 個待決策 | ⬜ 決策後實作外送／訂房按鈕 |
| 12 | 沒有官網／教學頁（競品有） | ⬜ 見 §4-H |

## 3. 競品對照

> 競品資料來源：使用者提供的 4 張截圖，以及 imfoodie.tw 官網。這次沒有電腦操作權限，沒能親自操作 LINE。§3.3 列出要人工確認的項目。

### 3.1 功能對照表

| 功能 | I'm Foodie | 貪吃狗 | 差距 |
|---|---|---|---|
| 支援平台 | IG、TikTok、YouTube、FB | IG、FB、TikTok、YouTube、Google Maps 連結，也能直接打店名 | 貪吃狗較廣 |
| 一支影片多個地點 | ✅ 一次解析 3 個，各自分類（飯店／景點／酒吧） | ✅ 有，但是勾選清單（☐/☑），每勾一次就來回一次 postback，而且只寫「餐廳」 | **呈現方式落後** |
| 結果卡片 | 輪播卡：依類型配色的標頭＋emoji、星等、地址、電話 | 單張卡，按鈕依序是食記／地圖／撥號／官網＋AI 標籤 | 競品資訊層次比較清楚 |
| 收藏流程 | 先預覽，每張卡「加入收藏」，quick reply「全部加入收藏」 | 自動存進當前食記 | 各有優點，見 §4-A |
| 重複偵測 | ✅「這家店已經在你的收藏中囉！」 | ✅ 已有（commit `c7fbe0d`） | 持平，可以多加「去編輯」按鈕 |
| 分享單一地點 | ✅「分享餐廳」 | ❌ 結果卡沒有分享按鈕 | **缺** |
| 回原始影片 | ✅ | 有存 `post_url`，但結果卡沒按鈕 | **缺按鈕** |
| 回報錯誤 | ✅ 每張卡都有 | ❌，但已經有 `codex_review_queue`＋autofix agent 可以接 | **缺入口** |
| 個人評分 | 5 星＋「你還沒評分」提示 | 「標記為吃過」紀錄 | 競品比較直覺 |
| 標籤系統 | 自動「標記特色」（中價位、酒吧）＋可選標籤＋自訂標籤＋小筆記 | AI 標籤（只出現在卡片）＋`search_tags` | **缺自訂標籤、價位標籤和筆記 UI** |
| 收藏頁 | 列表／地圖分頁、用路名或地標搜尋、篩選器、地圖卡附照片 | 地圖＋列表、附近搜尋 | 競品的搜尋和篩選比較完整 |
| 照片 | 地圖卡有店家照片 | 有存 IG 預覽圖，但卡片沒用到 | **缺呈現** |
| 公開整份清單 | ✅ | ✅ 分享連結 `/s/<token>` | 持平 |
| 官網／教學 | ✅ imfoodie.tw | ❌ | **缺** |
| 口味配對、AI 推薦、匯入 Google 評論 | 「即將推出」 | 已有附近推薦和本本推薦 | 貪吃狗領先 |
| 群組共用食記 | 沒提到 | ✅ | **貪吃狗獨有** |
| 投票／抽籤 | 沒提到 | ✅ | **貪吃狗獨有** |
| 停車資訊 | 沒提到 | ✅ | **貪吃狗獨有** |
| 差評預警 | 沒提到 | ✅（有 ToS 風險，見 P0-5） | 貪吃狗獨有 |
| 多本食記（旅程） | 沒提到 | ✅ | 貪吃狗獨有 |
| 排行榜／養成 | 沒提到 | ✅ | 貪吃狗獨有 |
| 匯出 Sheets、CSV、Google 地圖 | 沒提到 | ✅ | 貪吃狗獨有 |

### 3.2 結論

貪吃狗的功能**比較多**，但競品在「貼連結後的第一眼」和「收藏後的整理」做得比較好，而這兩個正是新用戶留不留下來的關鍵。貪吃狗的群組、投票、停車是競品沒有的護城河，應該在結果卡和官網上主動露出。

### 3.3 要在 LINE 上人工確認的競品項目

- 群組裡的行為（會不會回、有沒有共用清單）
- Rich menu 內容與新手引導（加好友時的第一則訊息）
- 免費額度或付費方案
- 傳圖片或截圖時會不會解析（「照片擷取系統」）
- 「回報錯誤」點下去之後的流程

## 4. 改善計畫（依優先序）

**A. 結果卡改成輪播卡（P1，影響最大）** ✅ 2026-10-29 完成，未部署
- 每個地點一張 bubble。標頭依 `place_type` 配色＋emoji（🍜 餐廳／📷 景點／🏨 飯店／🍺 酒吧），內容是星等、評論數、地址、電話，有 IG 預覽圖時當 hero 圖。
- 流程：**單一地點維持自動收藏**（這是貪吃狗比較快的地方），卡上改顯示「✅ 已收藏・移除」。**多個地點改成預覽輪播**，每張卡有「加入收藏」，再加 quick reply「全部加入收藏」，取代現在的勾選清單。
- 按鈕最多 5 個：收藏或食記、分享、原始影片、地圖、回報錯誤；官網和撥號放進卡片內文的連結。

**B. 回報錯誤（P1，成本低）** ✅ 2026-10-29 完成，未部署
postback `tg_report|loc=...` 後讓使用者選原因（店名錯／地址錯／不是這家／其他），寫進現有的 `_enqueue_codex_review`，交給 autofix agent 處理。

**C. 分享（P1）**
用 `https://line.me/R/share?text=` 帶入店名＋公開的地點頁 `/p/<location_id>`（新增一個唯讀頁，顯示影片連結、星等、地圖）。群組情境另加「丟到投票」。

**D. 記錄面板（P2）**
在網頁把「標記為吃過」升級成底部滑出面板：5 星個人評分、自動特色標籤（Google `priceLevel` 轉成價位，`ai_labels` 轉成特色）、可選標籤、自訂標籤、小筆記。地圖卡上加「你還沒評分」的提示。

**E. 收藏頁搜尋與篩選（P2）**
搜尋框支援路名和地標（Geocoding 之後移動地圖）。篩選器可依類型、標籤、個人評分、吃過／沒吃過、食記本篩選。

**F. 照片（P2）**
先用已經存下的 IG 預覽圖（零成本），再評估 Google Place Photos（要另計 SKU 費用，必須先走 `cost_policy.py`）。

**G. 截圖解析（P3）**
1:1 傳截圖時用多模態模型抽出店名，再走原本的文字店名流程。這也順便取代 P0-4 的箴言回覆。

**H. 官網（P1）**
一頁式就好：三步驟教學（貼連結 → 自動整理 → 群組投票）、**群組／投票／停車的差異化**、加好友 QR、隱私權政策、服務條款。
網址與公開頁（含 §4-C 的 `/p/`）的完整設計見 `hoja_web_app/docs/superpowers/specs/2026-10-29-foodiedog-public-site-design.md`。

## 5. 這次的程式改動（未部署）

- `src/linet.py`：webhook 開頭初始化 `reply = None`（修圖片訊息崩潰）；刪掉多選卡重複的標題。
- `src/agicto_provider.py`：新增 `reasoning_effort()`，同步和 async 兩條請求都會帶上。
- `tests/test_webhook_async_url.py`：新增圖片訊息只回一次的測試。
- `tests/test_agicto_routing.py`：新增 `reasoning_effort` 的預設值和關閉測試。

部署方式：`sudo systemctl restart hoja_recorder`。部署前要先處理 P0-3 的未提交程式，避免一起被帶上線。

## 6. 輪播卡與回報錯誤（2026-10-29）

### 修掉的根因

| 問題 | 修法 |
|---|---|
| IG、TikTok 被寫死成單店（`prefer_single_store`），這支 reel 只會存一家 | 改成只要兩個以上地點都在 Google 比對成功（`selected`），就改走輪播卡；比對不到的照舊走單店流程 |
| 候選抽取的 prompt 只找「餐廳」 | 社群貼文改抽「地點」（餐廳、咖啡廳、酒吧、飯店民宿、景點）；其他呼叫端維持原本行為 |
| 食物 gate 判定飯店貼文「非餐飲」，回覆「強烈譴責」 | 社群貼文的 gate 也接受具體的飯店、景點、酒吧 |
| **同一篇貼文的多個地點共用一個來源**，第二個以後會被連回第一個並顯示「已存過」（舊的文章多選也中了） | place core 加上 `source_place_key`：每個地點各自成為獨立來源（`#place=<google_place_id>`）；`original_url` 不變 |
| IG 的 `dlrf` 分享參數沒被去掉，同一支 reel 會變成不同來源 | 加進追蹤參數清單 |
| 「國立傳統藝術中心」被比對成**同名公車站** | 候選池有正常地點時，排除公車站、停車場 |

### 驗證：https://www.instagram.com/reel/Deoa3fXRGCb/

真實爬蟲、LLM 和 Google（session 與寫入用記憶體替身，正式環境的資料庫沒有任何寫入）：

- 解析耗時 11.4 秒，產出 3 張卡：🏨 村却國際溫泉酒店 4.7（32,424）、📷 宜蘭國立傳統藝術中心 4.7（434）、🍺 The Roof 190 星空酒吧 4.2（531）。跟競品抓到的是同一組。
- 「加入收藏」、「全部加入收藏」（已收藏的不會重寫）、回報原因選單、回報寫進佇列，都通過。3 筆寫入各自帶著不同的 place key。
- LINE `validate/push` 和 `validate/reply` 都回 200（輪播 7 KB）；單店卡（含回報按鈕）和回報選單也是 200。
- 測試：bot 411 通過（新增 `tests/test_place_carousel.py` 等 34 個），網頁 115 通過。

### 行為說明

- 輪播卡最多 6 個地點，session 保留 30 分鐘。點卡時才寫入，第一次儲存才扣每日連結額度，一張輪播只扣一次。
- 群組中誰點的就記在誰名下，寫進群組食記。
- 回報寫進 `hoja_codex_review_queue`（`payload.kind = "user_report"`，`status = queued`），目前還沒有任何程式在處理這個佇列。
- 成本：只有抽到兩個以上候選時，才會對每個候選查一次 Google（平行查，最多 6 次）。

## 7. 部署紀錄（2026-10-29 19:14 UTC）

- **上線內容**：HEAD `3d9b85e` 加上 §5、§6 的修改，以 `systemctl restart hoja_recorder` 部署。部署前在 HEAD 的乾淨副本上跑過測試：411 通過。
- **沒上線的**：staged 的 Markdown 文件功能。原因是網頁端還沒有 `/api/docs/internal`（目前回 404），`HOJA_DOC_API_SECRET` 也還沒設，上線後群組裡的長清單訊息都會收到錯誤回覆。這份改動完整保留在 `git stash` 裡，名稱是「hold-back 2026-10-29: markdown-docs WIP…」。
- **網頁沒有重啟**：place core 的改動向下相容，網頁端的未 commit 改動也沒有上線。
- **回滾**：`git checkout -- src/ tests/`（回到 HEAD），然後 `sudo systemctl restart hoja_recorder`。要回到部署前的完整工作狀態，就在回滾後執行 `git stash pop`。
- ⚠️ `.github/workflows/deploy.yml` 會在這台機器上執行 `git reset --hard origin/main`，兩個 repo 裡未 commit 的改動都會被清掉。push 到 main 之前，要先 commit 或另外保存。
- **19:16 UTC 第一次線上實測**：新的 gate 生效（飯店貼文不再被譴責），但 `gemini-3.8-flash` 抽取地點時回了壞掉的 JSON，所以只存了一家，沒有輪播卡。對同一支 reel 各測 5 次：`gemini-3.8-flash` 成功 2 次，`gemini-3-flash-preview` 成功 5 次（2.7–3.8 秒）。
- **19:20 UTC 換模型**（使用者同意）：在 `hoja_global_config` 設定 `agicto_chat_model = gemini-3-flash-preview`，這個值優先於 `.env`，60 秒內生效、不用重啟。要改回去，把這筆刪掉或改回原值即可。
- 之後補上 `agicto_reasoning_effort` 進 `CONFIG_KEYS`，讓後台也能調推理強度。已寫進磁碟，**下次重啟才會生效**。
- **19:36 UTC 線上收藏驗證**：在輪播卡點「加入收藏」（宜蘭傳藝園區），寫入獨立來源 `…/reel/Deoa3fXRGCb/#place=ChIJjReEGkPvZzQR_8WyhotGs1o`，沒有被當成重複。單店卡的回報已寫進佇列（`hoja_codex_review_queue` 第 7 筆）。
- **19:39 UTC 輪播卡改版**（依使用者回饋：不要照抄競品）：加回 📞 電話預約、🌐 網站預約（FB、inline 等平台照舊偵測）、➤ 現在出發（Google Maps 導航連結），內文分成 📝 貼文總結、🤖 Google Gemini 總結，餐廳、酒吧、咖啡廳列出 👑 推薦餐點。測試 417 通過，LINE validate 回 200。
- **輪播卡第二版（等 code-69 改完 dual write 和網址前綴後才改，尚未部署）**：emoji 不再跟 imfoodie 重複（🛏️🏞️🍸🍜🥐🐾、🦴📱🏠☎️🚩）；收藏按鈕改成「🦴 收藏到［當前食記］」，quick reply 改成「🦴 全部收藏到［當前食記］」；Google 總結改名「💬 Google 評論總結」並取消行數限制；「➤ 開始導航」；新增「🅿️ 停車地圖」；回報錯誤改成色塊按鈕。
  - 停車地圖：網頁端新增 `/u/parking`（用座標開，未收藏的地點和群組成員都能用；已收藏的地點會轉到原本有快取的停車頁）和 `/u/parking/lots`。停車頁沒有快取時會自動搜尋並顯示進度條。收藏成功後 bot 會在背景預先抓停車資料。
  - 測試：bot 427、網頁 134 全部通過；用真實 session 資料送 LINE validate 回 200（13 KB）。
  - **部署要 bot 和網頁一起重啟**，網頁端會同時帶上：使用者的 Markdown 文件網頁端和 test_v2 等未 commit 改動、code-69 的路徑前綴與 session cookie 改名（所有人要重新登入一次）。
