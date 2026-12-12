#!/usr/bin/env bash
# Deploy / update on the public server: pull main, rebuild, restart with HTTPS, health check.
# Run from the repo folder on the server: ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

[ -f .env ] || { echo ".env missing – cp .env.example .env and set DOMAIN"; exit 1; }
DOMAIN=$(grep -E '^DOMAIN=' .env | cut -d= -f2- | tr -d '"' | xargs)
[ -n "$DOMAIN" ] || { echo "Set DOMAIN in .env"; exit 1; }

git fetch --quiet origin
git checkout --quiet main
git pull --ff-only --quiet origin main
echo "Deploying $(git log -1 --format='%h %s')"

compose=(docker compose -f compose.yaml -f compose.prod.yaml)
"${compose[@]}" pull --quiet caddy web
"${compose[@]}" up -d --build --remove-orphans
docker image prune -f >/dev/null

echo -n "Health check https://$DOMAIN/api/health ... "
for i in $(seq 1 30); do
  if curl -fsS -m 5 "https://$DOMAIN/api/health" >/dev/null 2>&1; then echo "ok"; exit 0; fi
  sleep 2
done
echo "FAILED"; "${compose[@]}" ps; "${compose[@]}" logs --tail 30; exit 1
