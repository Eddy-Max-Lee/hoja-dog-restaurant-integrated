#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/code/hoja_dog_integrated/bot"
WEB_APP_DIR="/code/hoja_dog_integrated/web"
BOT_SERVICE_NAME="hoja_recorder.service"
WEB_SERVICE_NAME="hoja_webapp.service"
CACHE_PURGE_SERVICE_NAME="hoja-place-cache-purge.service"
CACHE_PURGE_TIMER_NAME="hoja-place-cache-purge.timer"
BOT_SYSTEMD_UNIT="/etc/systemd/system/${BOT_SERVICE_NAME}"
WEB_SYSTEMD_UNIT="/etc/systemd/system/${WEB_SERVICE_NAME}"
NGINX_SITE="/etc/nginx/sites-available/twtools"
ENV_FILE="/code/hoja_dog_integrated/.env"
SERVICE_USER="${SUDO_USER:-$(stat -c '%U' "${APP_DIR}")}"
SERVICE_GROUP="$(id -gn "${SERVICE_USER}")"

ensure_env_key() {
  local key="$1"
  local value="$2"
  if ! sudo grep -qE "^${key}=" "${ENV_FILE}"; then
    echo "${key}=${value}" | sudo tee -a "${ENV_FILE}" >/dev/null
  fi
}

echo "[1/8] Checking project and virtualenv..."
cd "${APP_DIR}"
if [[ ! -x "${APP_DIR}/venv/bin/python" ]]; then
  echo "Virtualenv not found at ${APP_DIR}/venv. Create it first."
  exit 1
fi
if [[ ! -d "${WEB_APP_DIR}" ]]; then
  echo "Web app directory not found: ${WEB_APP_DIR}"
  exit 1
fi

echo "[2/8] Installing Python dependencies..."
"${APP_DIR}/venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

echo "[3/8] Writing environment file (${ENV_FILE})..."
if [[ ! -f "${ENV_FILE}" ]]; then
  sudo tee "${ENV_FILE}" >/dev/null <<'EOF'
# LINE
LINE_CHANNEL_ACCESS_TOKEN=REPLACE_WITH_LINE_CHANNEL_ACCESS_TOKEN
LINE_CHANNEL_SECRET=REPLACE_WITH_LINE_CHANNEL_SECRET
LINE_CHANNEL_ID=REPLACE_WITH_LINE_CHANNEL_ID
LINE_LOGIN_CHANNEL_ID=REPLACE_WITH_LINE_LOGIN_CHANNEL_ID
LINE_LOGIN_CHANNEL_SECRET=REPLACE_WITH_LINE_LOGIN_CHANNEL_SECRET
LINE_LOGIN_REDIRECT_URI=https://twtools.xyz/u/redirect/callback

# AI
HF_TOKEN=REPLACE_WITH_HF_TOKEN
HF_TOKEN_BACKUP=REPLACE_WITH_HF_TOKEN_BACKUP
GOOGLE_API_KEY=REPLACE_WITH_GOOGLE_API_KEY
GOOGLE_MAPS_API_KEY=REPLACE_WITH_GOOGLE_MAPS_API_KEY

# PostgreSQL
POSTGRES_DB=hoja
POSTGRES_USER=postgres
POSTGRES_PASSWORD=REPLACE_WITH_STRONG_POSTGRES_PASSWORD
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
EOF
  sudo chmod 600 "${ENV_FILE}"
fi

ensure_env_key "HF_TOKEN" "REPLACE_WITH_HF_TOKEN"
ensure_env_key "HF_TOKEN_BACKUP" "REPLACE_WITH_HF_TOKEN_BACKUP"
ensure_env_key "GOOGLE_API_KEY" "REPLACE_WITH_GOOGLE_API_KEY"
ensure_env_key "GOOGLE_MAPS_API_KEY" "REPLACE_WITH_GOOGLE_MAPS_API_KEY"
ensure_env_key "LINE_LOGIN_CHANNEL_ID" "REPLACE_WITH_LINE_LOGIN_CHANNEL_ID"
ensure_env_key "ADMIN_LINE_USER_ID" "REPLACE_WITH_ADMIN_LINE_USER_ID"
ensure_env_key "LINE_LOGIN_CHANNEL_SECRET" "REPLACE_WITH_LINE_LOGIN_CHANNEL_SECRET"
ensure_env_key "LINE_LOGIN_REDIRECT_URI" "https://twtools.xyz/u/redirect/callback"
ensure_env_key "POSTGRES_DB" "hoja"
ensure_env_key "POSTGRES_USER" "postgres"
ensure_env_key "POSTGRES_PASSWORD" "REPLACE_WITH_STRONG_POSTGRES_PASSWORD"
ensure_env_key "POSTGRES_HOST" "127.0.0.1"
ensure_env_key "POSTGRES_PORT" "5432"
ensure_env_key "HOJA_DOC_API_SECRET" "$(openssl rand -hex 32)"
ensure_env_key "FLASK_SECRET_KEY" "$(openssl rand -hex 32)"

sudo chmod 600 "${ENV_FILE}"

echo "[4/8] Writing bot systemd service (${BOT_SYSTEMD_UNIT})..."
sudo tee "${BOT_SYSTEMD_UNIT}" >/dev/null <<EOF
[Unit]
Description=Hoja AI Restaurant Recorder Service (TanChiGou)
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
WorkingDirectory=${APP_DIR}
EnvironmentFile=-${ENV_FILE}
Environment=PYTHONUNBUFFERED=1
Environment=PATH=${APP_DIR}/venv/bin
Environment=PYTHONPATH=${APP_DIR}/src
ExecStartPre=${APP_DIR}/venv/bin/python ${APP_DIR}/scripts/migrate_place_schema.py
ExecStart=${APP_DIR}/venv/bin/gunicorn -w 2 -b 127.0.0.1:8000 --chdir ${APP_DIR}/src linet:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

echo "[5/8] Writing webapp systemd service (${WEB_SYSTEMD_UNIT})..."
sudo tee "${WEB_SYSTEMD_UNIT}" >/dev/null <<EOF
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

echo "[6/9] Writing provider cache cleanup service and timer..."
HOJA_SERVICE_USER="${SERVICE_USER}" \
  HOJA_SERVICE_GROUP="${SERVICE_GROUP}" \
  HOJA_ENV_FILE="${ENV_FILE}" \
  "${APP_DIR}/scripts/install_place_cache_purge_timer.sh"

echo "[7/9] Ensuring Nginx proxies bot + webapp..."
if [[ -L /etc/nginx/sites-enabled/hoja_recorder ]]; then
  sudo rm -f /etc/nginx/sites-enabled/hoja_recorder
fi
if ! sudo grep -q "location = /callback" "${NGINX_SITE}"; then
  sudo awk '
    BEGIN { inserted=0 }
    {
      print
      if (!inserted && $0 ~ /^[[:space:]]*server_name[[:space:]]+twtools\.xyz;/) {
        print ""
        print "    location = /callback {"
        print "        proxy_pass         http://127.0.0.1:8000/callback;"
        print "        proxy_http_version 1.1;"
        print "        proxy_set_header   Host $host;"
        print "        proxy_set_header   X-Real-IP $remote_addr;"
        print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
        print "        proxy_set_header   X-Forwarded-Proto $scheme;"
        print "    }"
        print ""
        print "    location ^~ /u/ {"
        print "        proxy_pass         http://127.0.0.1:7001;"
        print "        proxy_http_version 1.1;"
        print "        proxy_set_header   Host $host;"
        print "        proxy_set_header   X-Real-IP $remote_addr;"
        print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
        print "        proxy_set_header   X-Forwarded-Proto $scheme;"
        print "    }"
        print ""
        print "    location = /get_locations {"
        print "        proxy_pass         http://127.0.0.1:7001/get_locations;"
        print "        proxy_http_version 1.1;"
        print "        proxy_set_header   Host $host;"
        print "        proxy_set_header   X-Real-IP $remote_addr;"
        print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
        print "        proxy_set_header   X-Forwarded-Proto $scheme;"
        print "    }"
        print ""
        print "    location = /health/maps-key {"
        print "        proxy_pass         http://127.0.0.1:7001/health/maps-key;"
        print "        proxy_http_version 1.1;"
        print "        proxy_set_header   Host $host;"
        print "        proxy_set_header   X-Real-IP $remote_addr;"
        print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
        print "        proxy_set_header   X-Forwarded-Proto $scheme;"
        print "    }"
        print ""
        inserted=1
      }
    }
  ' "${NGINX_SITE}" | sudo tee "${NGINX_SITE}.tmp" >/dev/null
  sudo mv "${NGINX_SITE}.tmp" "${NGINX_SITE}"
else
  if ! sudo grep -q "location \^~ /u/" "${NGINX_SITE}"; then
    sudo awk '
      BEGIN { inserted=0; in_callback=0 }
      {
        print
        if (!inserted && $0 ~ /^[[:space:]]*location[[:space:]]*=[[:space:]]*\/callback[[:space:]]*\{/) {
          in_callback=1
          next
        }
        if (!inserted && in_callback && $0 ~ /^[[:space:]]*\}[[:space:]]*$/) {
          print ""
          print "    location ^~ /u/ {"
          print "        proxy_pass         http://127.0.0.1:7001;"
          print "        proxy_http_version 1.1;"
          print "        proxy_set_header   Host $host;"
          print "        proxy_set_header   X-Real-IP $remote_addr;"
          print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
          print "        proxy_set_header   X-Forwarded-Proto $scheme;"
          print "    }"
          print ""
          print "    location = /get_locations {"
          print "        proxy_pass         http://127.0.0.1:7001/get_locations;"
          print "        proxy_http_version 1.1;"
          print "        proxy_set_header   Host $host;"
          print "        proxy_set_header   X-Real-IP $remote_addr;"
          print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
          print "        proxy_set_header   X-Forwarded-Proto $scheme;"
          print "    }"
          print ""
          print "    location = /health/maps-key {"
          print "        proxy_pass         http://127.0.0.1:7001/health/maps-key;"
          print "        proxy_http_version 1.1;"
          print "        proxy_set_header   Host $host;"
          print "        proxy_set_header   X-Real-IP $remote_addr;"
          print "        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;"
          print "        proxy_set_header   X-Forwarded-Proto $scheme;"
          print "    }"
          print ""
          inserted=1
          in_callback=0
        }
      }
    ' "${NGINX_SITE}" | sudo tee "${NGINX_SITE}.tmp" >/dev/null
    sudo mv "${NGINX_SITE}.tmp" "${NGINX_SITE}"
  fi
fi

echo "[8/9] Migrating normalized place schema..."
sudo bash -c "set -a; source '${ENV_FILE}'; set +a; cd '${APP_DIR}'; PYTHONPATH=src venv/bin/python scripts/migrate_place_schema.py"

echo "[9/9] Reloading services..."
sudo nginx -t
sudo systemctl daemon-reload
sudo systemctl enable --now "${BOT_SERVICE_NAME}"
sudo systemctl enable --now "${WEB_SERVICE_NAME}"
sudo systemctl enable --now "${CACHE_PURGE_TIMER_NAME}"
sudo systemctl restart "${BOT_SERVICE_NAME}"
sudo systemctl restart "${WEB_SERVICE_NAME}"
sudo systemctl reload nginx

echo "[9/9] Done. Current status:"
sudo systemctl --no-pager --full status "${BOT_SERVICE_NAME}" | sed -n '1,18p'
echo ""
sudo systemctl --no-pager --full status "${WEB_SERVICE_NAME}" | sed -n '1,18p'
echo ""
echo "LINE Webhook: https://twtools.xyz/callback"
echo "User map URL format: https://twtools.xyz/u/<line_user_id>?lat=<lat>&lng=<lng>"
