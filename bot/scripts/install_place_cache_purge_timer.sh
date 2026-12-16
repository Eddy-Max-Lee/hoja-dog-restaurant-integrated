#!/usr/bin/env bash
# Install the retention units from checked-in templates without partial reads.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
ENV_FILE="${HOJA_ENV_FILE:-/code/hoja_dog_integrated/.env}"
RECORDER_SERVICE_USER="$(systemctl show -p User --value hoja_recorder.service 2>/dev/null || true)"
SERVICE_USER="${HOJA_SERVICE_USER:-${RECORDER_SERVICE_USER:-$(stat -c '%U' "${APP_DIR}")}}"
SERVICE_GROUP="${HOJA_SERVICE_GROUP:-$(id -gn "${SERVICE_USER}")}"

install_unit() {
  local template="$1"
  local target="$2"
  local rendered

  rendered="$(mktemp)"
  if ! sed \
    -e "s|@APP_DIR@|${APP_DIR}|g" \
    -e "s|@ENV_FILE@|${ENV_FILE}|g" \
    -e "s|@SERVICE_USER@|${SERVICE_USER}|g" \
    -e "s|@SERVICE_GROUP@|${SERVICE_GROUP}|g" \
    "${template}" >"${rendered}"; then
    rm -f "${rendered}"
    return 1
  fi

  sudo install -D -m 0644 "${rendered}" "${target}.new"
  rm -f "${rendered}"
  sudo mv -f "${target}.new" "${target}"
}

install_unit \
  "${APP_DIR}/systemd/hoja-place-cache-purge.service.template" \
  "${SYSTEMD_DIR}/hoja-place-cache-purge.service"
install_unit \
  "${APP_DIR}/systemd/hoja-place-cache-purge.timer" \
  "${SYSTEMD_DIR}/hoja-place-cache-purge.timer"
