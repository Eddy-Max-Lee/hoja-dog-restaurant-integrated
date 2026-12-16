#!/usr/bin/env bash
set -euo pipefail

WEB_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
: "${RECORDER_SRC_DIR:=${WEB_DIR}/../bot/src}"
: "${HOJA_PLACE_DUAL_WRITE:=true}"
export RECORDER_SRC_DIR HOJA_PLACE_DUAL_WRITE

test -d "${RECORDER_SRC_DIR}/hoja_place_core"

export HOJA_DEV_RELOAD=1
: "${PORT:=7000}"
export PORT

python3 "${WEB_DIR}/main.py"
