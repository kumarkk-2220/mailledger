#!/bin/sh
set -e
case "$1" in
  api)
    alembic upgrade head
    exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'
    ;;
  worker)
    exec python -m app.worker.main
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  demo)
    exec python -m app.tools.demo
    ;;
  eval-llm)
    shift; exec python -m app.tools.eval_llm "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
