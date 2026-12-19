#!/bin/sh
# 一個映像檔跑 web／worker／beat：docker compose 用第一個參數決定角色。
set -e

prepare() {
  python manage.py migrate --noinput
  if [ "${DEMO_MODE:-0}" = "1" ] || [ "${DEMO_MODE:-0}" = "true" ]; then
    python manage.py seed_demo
  fi
}

case "${1:-web}" in
  web)
    prepare
    exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers "${WEB_CONCURRENCY:-3}" \
      --access-logfile - --forwarded-allow-ips "*"
    ;;
  all-in-one)
    # 免費方案只有一個網站服務：web、worker、beat 跑在同一個容器（網站休眠時背景任務也會停）
    prepare
    exec honcho -f Procfile.all-in-one start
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
