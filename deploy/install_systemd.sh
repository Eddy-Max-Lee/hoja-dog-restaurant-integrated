#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/.env"
SERVICE_USER="${HOJA_SERVICE_USER:-deployer}"
SERVICE_GROUP="$(id -gn "${SERVICE_USER}")"
GUNICORN="$(command -v gunicorn)"

if [[ ${EUID} -ne 0 ]]; then
  echo "Run as root" >&2
  exit 1
fi
test -f "${ENV_FILE}"
test -d "${ROOT_DIR}/bot/src/hoja_place_core"
test -f "${ROOT_DIR}/web/main.py"
chown "${SERVICE_USER}:${SERVICE_GROUP}" "${ENV_FILE}"
chmod 600 "${ENV_FILE}"
install -d -o "${SERVICE_USER}" -g "${SERVICE_GROUP}" "${ROOT_DIR}/bot/image/previews"

cat > /etc/systemd/system/hoja_recorder.service <<EOF
[Unit]
Description=Hoja Dog LINE bot
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
WorkingDirectory=${ROOT_DIR}/bot
EnvironmentFile=${ENV_FILE}
Environment=HOJA_ENV_FILE=${ENV_FILE}
Environment=PYTHONPATH=${ROOT_DIR}/bot/src
Environment=HOJA_IMAGE_DIR=${ROOT_DIR}/bot/image
ExecStart=${GUNICORN} --preload -w 2 -b 127.0.0.1:8000 --chdir ${ROOT_DIR}/bot/src linet:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/hoja_webapp.service <<EOF
[Unit]
Description=Hoja Dog web app
After=network.target hoja_recorder.service

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
WorkingDirectory=${ROOT_DIR}/web
EnvironmentFile=${ENV_FILE}
Environment=HOJA_ENV_FILE=${ENV_FILE}
Environment=PYTHONPATH=${ROOT_DIR}/web:${ROOT_DIR}/bot/src
Environment=RECORDER_SRC_DIR=${ROOT_DIR}/bot/src
Environment=HOJA_IMAGE_DIR=${ROOT_DIR}/bot/image
Environment=HOJA_PLACE_DUAL_WRITE=true
ExecStart=${GUNICORN} -w 2 -b 127.0.0.1:7001 --chdir ${ROOT_DIR}/web main:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl restart hoja_recorder.service
systemctl restart hoja_webapp.service
systemctl is-active --quiet hoja_recorder.service
systemctl is-active --quiet hoja_webapp.service
