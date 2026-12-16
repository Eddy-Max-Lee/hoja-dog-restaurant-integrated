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
