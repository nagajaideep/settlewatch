#!/bin/sh
# Starts the SettleWatch app. With EMBEDDED_SRE_BOT=true, the SRE bot also runs in this container on a
# private port (127.0.0.1:8000); the app relays authenticated alert webhooks from /ops/alerts to it.
# One container keeps a single-service free tier (e.g. Render) able to run every feature.
set -e

if [ "${EMBEDDED_SRE_BOT:-false}" = "true" ]; then
    export APP_URL="${APP_URL:-http://127.0.0.1:${PORT:-8080}}"
    export APP_LOG_FILE="${APP_LOG_FILE:-$LOG_FILE}"
    (
        cd /opt/sre-bot
        while true; do
            /opt/venv/bin/gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 120 \
                --access-logfile - "sre_bot.app:create_app()" || true
            echo "SRE bot exited; restarting in 5s" >&2
            sleep 5
        done
    ) &
fi

exec java $JAVA_OPTS -jar /app/app.jar
