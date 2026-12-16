#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "run this installer with sudo" >&2
  exit 1
fi

APP_DIR="${HOJA_RECORDER_DIR:-/code/hoja_dog_integrated/bot}"
WEB_APP_DIR="${HOJA_WEB_APP_DIR:-/code/hoja_dog_integrated/web}"
ENV_FILE="${HOJA_ENV_FILE:-/code/hoja_dog_integrated/.env}"
UNIT_FILE="${HOJA_WEBAPP_UNIT:-/etc/systemd/system/hoja_webapp.service}"
SERVICE_USER="${SUDO_USER:-$(stat -c '%U' "${APP_DIR}")}"
SERVICE_GROUP="$(id -gn "${SERVICE_USER}")"

if [[ ! -x "${APP_DIR}/venv/bin/gunicorn" ]]; then
  echo "gunicorn is not installed at ${APP_DIR}/venv/bin/gunicorn" >&2
  exit 1
fi
if [[ ! -d "${WEB_APP_DIR}" || ! -d "${APP_DIR}/src/hoja_place_core" ]]; then
  echo "Web app or shared place core is missing" >&2
  exit 1
fi

RENDERED_UNIT="$(mktemp)"
trap 'rm -f "${RENDERED_UNIT}"' EXIT

cat >"${RENDERED_UNIT}" <<EOF
[Unit]
Description=Hoja Web App Service (TanChiGou)
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
WorkingDirectory=${WEB_APP_DIR}
EnvironmentFile=-${ENV_FILE}
Environment=PYTHONUNBUFFERED=1
Environment=PATH=${APP_DIR}/venv/bin
Environment=PYTHONPATH=${WEB_APP_DIR}:${APP_DIR}/src
Environment=RECORDER_SRC_DIR=${APP_DIR}/src
Environment=HOJA_PLACE_DUAL_WRITE=true
ExecStartPre=/usr/bin/test -d ${APP_DIR}/src/hoja_place_core
ExecStart=${APP_DIR}/venv/bin/gunicorn -w 2 -b 127.0.0.1:7001 --chdir ${WEB_APP_DIR} main:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

install -D -m 0644 "${RENDERED_UNIT}" "${UNIT_FILE}.new"
mv -f "${UNIT_FILE}.new" "${UNIT_FILE}"
