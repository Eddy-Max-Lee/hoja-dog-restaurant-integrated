# 停車頁改版（2026-10-30，尚未部署）

依使用者提供的停車 App 截圖改版 `hoja_web_app/templates/restaurant_parking.html`：
- 全螢幕地圖，標題列浮在上方，右上角是重新搜索。
- 水滴形停車場圖釘：免費「免」、收費「$」、不明「P」；選中的那根會變色放大。
- 打開頁面先顯示全區的圖釘，左右滑動卡片會切換停車場，並把目的地和該停車場一起框進畫面。
- 卡片樣式：頂端淺藍色條「暫無即時車位資訊」＋第幾個／共幾個；下方是收費、營業時間、距離目的地、步行時間、車位數、汽機車，以及「x 分鐘前更新」。
- 底部是綠色大按鈕「點此導航至停車場入口」（直接開開車導航）；藍色車種切換、定位（顯示我的位置）、空照圖、回到目的地。

資料限制：OSM 在台灣沒有費率（`charge`），營業時間幾乎沒有，也沒有即時空位。實測 3 個地區 59 個停車場：0 筆有費率、約 1/3 有收費／免費標記、1 筆有營業時間。截圖裡的「$30」和即時車位，要另外接政府的停車資料（例如交通部 TDX 的停車場費率與即時剩餘車位，需要申請 API 金鑰）。

驗證：網頁 136 個測試通過；node --check 通過；headless Chrome 截圖檢查過手機（390×844）和桌機（1280×800）。

部署：`sudo chown deployer:deployer /code/hoja_web_app/templates/restaurant_parking.html && sudo systemctl restart hoja_webapp`（只帶上這次改版，上次重啟之後沒有其他人的改動）。
回滾：改版前的版本備份在 session 暫存目錄 `parking-ui/restaurant_parking.before.html`。

## 2026-10-31 第二版：側欄版面＋大地色系

- 橫向螢幕（landscape 且寬 ≥ 640px）與桌機（寬 ≥ 900px）：標題、車種篩選、停車場卡片清單、導航按鈕收進左側欄（`.panel`，寬 `min(400px, 44vw)`），地圖讓出右邊；定位鈕留在地圖右下角。
  - 側欄是直向清單，滑鼠滾輪原生捲動；捲動只是瀏覽，不改選取（避免地圖跟著亂跑），點卡片或圖釘才選取，選中的卡片有外框。
  - 直屏仍是底部橫向卡片；加上滾輪支援：一格滾輪換一張卡（320ms 節流），觸控板橫滑交給原生捲動。
  - CSS media query 與 JS `SIDE_LAYOUT_QUERY` 必須一致，`test_side_panel_layout_query_matches_between_css_and_js` 守住。
- 配色：藍色 FAB／分段鈕 → 深棕 `#5b4636`；綠色導航鈕 → 陶土 `#9a5b2e`；藍色卡片頂條 → 沙色 `#f1e6d3`；免費圖釘／更新點 → 橄欖 `#6b7f3a`；選中圖釘 → 深咖啡 `#3b2a1e`。
- 上一版備份：`scratchpad/parking-ui/restaurant_parking.v2-blue.html`。

## Google 停車場資料（未實作，待決定）

- 貪吃狗的「Google 評論總結」不是免費爬取：它是 Google Places API (New) Place Details 呼叫裡的 `reviewSummary` / `generativeSummary` 欄位（`src/hoja_place_core/cost_policy.py`），屬於付費 SKU，只是每月有免費額度。
- `cost_policy.py` 預設拒絕 `EXTRA_API_CALL`；為每個停車場多打 Places 就是這一類，要使用者明確同意。
- Places 對停車場有 `regularOpeningHours`，沒有停車費率欄位；費率只會出現在評論／評論總結文字裡。
- 提案：每個停車頁只打一次 Nearby Search（type=parking、500m、含營業時間），結果寫進現有 `parking_cache_json`，重看不再呼叫；在 GCP 設每日配額上限確保不超出免費額度。費率從評論總結擷取並標示「評論提到」。
