#!/bin/sh
# 一個映像檔跑 web／worker／beat：docker compose 用第一個參數決定角色。
set -e
case "${1:-web}" in
  web)
    python manage.py migrate --noinput
    if [ "${DEMO_MODE:-0}" = "1" ] || [ "${DEMO_MODE:-0}" = "true" ]; then
      python manage.py seed_demo
    fi
    exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers "${WEB_CONCURRENCY:-3}" \
      --access-logfile - --forwarded-allow-ips "*"
    ;;
  worker)
    exec celery -A config worker -l info --concurrency "${WORKER_CONCURRENCY:-2}"
    ;;
  beat)
    exec celery -A config beat -l info -S backoffice.platform.tasks.schedule:SettingsScheduler \
      --schedule /tmp/celerybeat-schedule
    ;;
  *)
    exec "$@"
    ;;
esac
