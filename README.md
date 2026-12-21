# Hoja Dog Integrated

This repository contains the current LINE bot (`bot/`) and web app (`web/`)
without either project's prior Git history. It is a new repository; no remote
is configured yet.

## Configuration

Copy `bot/.env.example` to the root `.env` and fill in the needed settings.
Both services use this one private file. The file is ignored by Git and must
be readable only by the service account (`chmod 600 .env`). Required settings
include `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_CHANNEL_SECRET`,
`POSTGRES_PASSWORD`, `FLASK_SECRET_KEY`, `HOJA_DOC_API_SECRET`, and
`ADMIN_LINE_USER_ID`. Set `GOOGLE_MAPS_API_KEY` and provider tokens for their
respective features. Rotate any credential that appeared in the former
repositories' Git history before publication.

## Run

Install `bot/requirements.txt` with Python 3.11 or a compatible version. For
local checks, set `PYTHONPATH=bot/src:web` and run the bot as `gunicorn -b
127.0.0.1:8000 --chdir bot/src linet:app` and the web app as `gunicorn -b
127.0.0.1:7001 --chdir web main:app` from this directory. Run
`sudo deploy/install_systemd.sh` to install and start the two production
services using this directory.

`bot/` and `web/` retain their project documentation and tests. The old
deployment workflows inside those subdirectories are historical source files;
they are not GitHub Actions workflows for this new repository.

## LINE 地點分享

單店地圖卡和輪播中的每張地點卡各自分享一個地點。預設使用 LINE 手機版的文字分享，內含店名、地址與地圖連結。新分享連結帶有簽章的圖卡識別碼。Bot 和 Web 使用同一個服務帳號，公開圖卡儲存於 ~/.local/share/foodiedog/cards.sqlite3，可用 FOODIEDOG_SHARE_DIR 指定共用目錄。遷移主機時請連同資料庫和 FLASK_SECRET_KEY 一起保留，讓舊連結仍可使用。

若要啟用 Flex 圖卡，請將 LINE Login 頻道的 LIFF Endpoint URL 設為 `https://twtools.xyz/u/share-place`，由頻道管理員在 LIFF 分頁同意條款並啟用 Share Target Picker。將共用 .env 的 `FOODIEDOG_SHARE_LIFF_ID` 設為該 LIFF ID，確認 `FOODIEDOG_LINE_BASIC_ID` 對應收件人要開啟的官方帳號，設定 `FOODIEDOG_SHARE_PICKER_ENABLED=1` 後重新啟動 hoja_webapp 和 hoja_recorder。設為 0 可讓新訊息恢復文字分享。既有 LINE 訊息的按鈕網址不會改變。

驗收時請用手機在 LINE 取得一張新卡，點「💚 分享給好友」，先取消再重試。確認收件人只看到選取的地點，可以開啟地圖。分享卡的「收藏到［我的食記］」和「回報錯誤」會開啟貪吃狗聊天並預填內容，收件人仍需自行按傳送。訂位體驗、再次分享和回報按鈕依序排列。
