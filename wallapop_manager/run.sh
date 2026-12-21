#!/bin/sh
set -e

mkdir -p /data/.config
export HOME="/data"
export XDG_CONFIG_HOME="/data/.config"
export HA_ADDON="1"
export DATA_DIR="/data"

if [ -f /data/options.json ]; then
  export APP_PASSWORD="$(python3 -c 'import json; print(json.load(open("/data/options.json")).get("app_password", "") or "")')"
  export GEMINI_API_KEY="$(python3 -c 'import json; print(json.load(open("/data/options.json")).get("gemini_api_key", "") or "")')"
  export NOTIFY_SERVICE="$(python3 -c 'import json; print(json.load(open("/data/options.json")).get("notify_service", "") or "")')"
  export POLL_INTERVAL_MINUTES="$(python3 -c 'import json; print(json.load(open("/data/options.json")).get("poll_interval_minutes", 0) or 0)')"
fi

exec uvicorn app.server:app --host 0.0.0.0 --port 8199 --proxy-headers --forwarded-allow-ips="*"
