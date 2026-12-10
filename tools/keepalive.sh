#!/bin/sh
# Render's free tier sleeps after ~15 minutes idle, and a cold start on 0.1 CPU
# costs 20-40 s, which would blow the 8 s limit on a later night's first event.
# Point an external pinger at /health every 5 minutes for the whole evaluation
# window. Run this from any always-on machine, or use an uptime monitor.
URL="${1:?usage: keepalive.sh https://your-service.onrender.com}"
while true; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 20 "$URL/health")
  echo "$(date '+%F %T') $code"
  sleep 300
done
