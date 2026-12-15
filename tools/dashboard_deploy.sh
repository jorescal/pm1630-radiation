#!/usr/bin/env bash
# Deploy the private dashboard (Hosting site pm1630-dashboard) + Firestore `pm1630` rules.
# Run in Cloud Shell from the section clone:  bash tools/dashboard_deploy.sh <GCP_PROJECT_ID>
# Then checks that an unauthenticated browser still cannot read or write (expects 403 / PERMISSION_DENIED).
set -euo pipefail
P="${1:?usage: bash tools/dashboard_deploy.sh <GCP_PROJECT_ID>}"
cd "$(dirname "$0")/../dashboard"
grep -q acknowledged_at firestore.rules || { echo "STOP: new rules not present (git pull)"; exit 1; }

echo "== 1. deploy hosting + rules"
firebase deploy --only hosting,firestore:rules --project "$P"

echo "== 2. unauthenticated access must be denied"
B="https://firestore.googleapis.com/v1/projects/$P/databases/pm1630/documents"
echo -n "  read alarms:   "; curl -s -o /dev/null -w '%{http_code}\n' "$B/alarms?pageSize=1"
echo -n "  write alarms:  "; curl -s -o /dev/null -w '%{http_code}\n' -X PATCH -H 'Content-Type: application/json' \
  "$B/alarms/nonexistent-check?updateMask.fieldPaths=acknowledged" -d '{"fields":{"acknowledged":{"booleanValue":true}}}'
echo "== DONE (expect 403 twice)"
