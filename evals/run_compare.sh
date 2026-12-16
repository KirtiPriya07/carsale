#!/usr/bin/env bash
# Golden-set A/B across text models. Usage: evals/run_compare.sh gpt-4o-mini gpt-4.1-mini
# Restarts the backend with OPENAI_TEXT_FALLBACK_MODEL overridden (env wins over .env), runs promptfoo, prints pass rate.
set -a; . ./.env; set +a
export PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1
for MODEL in "$@"; do
  for pid in $(netstat -ano | grep "127.0.0.1:8010" | grep LISTEN | awk '{print $5}' | sort -u); do taskkill //F //PID $pid >/dev/null 2>&1; done
  sleep 1
  (cd backend && OPENAI_TEXT_FALLBACK_MODEL=$MODEL .venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 > ../scripts/spike_output/server.log 2>&1 &)
  for i in $(seq 1 25); do curl -s 127.0.0.1:8010/healthz >/dev/null && break; sleep 1; done
  (cd evals && npx promptfoo eval -c golden.yaml --no-cache -o "results-$MODEL.json" --no-progress-bar 2>&1 | grep -E "passed|failed|errors|Duration" | sed "s/^/[$MODEL] /")
done
