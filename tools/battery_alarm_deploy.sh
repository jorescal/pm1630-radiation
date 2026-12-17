#!/usr/bin/env bash
# Battery alarm state (2026-12-16): pm1630-ingest evaluates LOW <= 20 % / CRITICAL <= 10 % and raises
# battery_low / battery_critical alarms; pm1630-public exposes battery {pct, state}; the public page shows it.
# Run in Cloud Shell from the section clone:  bash tools/battery_alarm_deploy.sh <GCP_PROJECT_ID>
# Source deploys keep each service's env, secrets, SA and limits. Never prints the device id (length only).
set -euo pipefail
P="${1:?usage: bash tools/battery_alarm_deploy.sh <GCP_PROJECT_ID>}"
R=us-central1
cd "$(dirname "$0")/.."
grep -q battery_state ingest/main.py && grep -q '"battery":' public-api/main.py || { echo "STOP: new code not present (git pull)"; exit 1; }

echo "== 1. current revisions (read-only)"
for s in pm1630-ingest pm1630-public; do
  echo "  $s: $(gcloud run services describe $s --region $R --project "$P" --format='value(status.latestReadyRevisionName)')"
done
DEV=$(gcloud run services describe pm1630-public --region $R --project "$P" --format=json \
  | python3 -c 'import json,sys;e=json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env",[]);print(next(x["value"] for x in e if x["name"]=="DEVICE_ID"))')
echo "  DEVICE_ID found (length ${#DEV})"

echo "== 2. deploy pm1630-ingest (battery evaluation)"
gcloud run deploy pm1630-ingest --source ingest --region $R --project "$P" --quiet
echo "== 3. deploy pm1630-public (battery in the JSON)"
gcloud run deploy pm1630-public --source public-api --region $R --project "$P" --max-instances 1 --quiet
echo "== 4. deploy the public page"
(cd public-page && firebase deploy --only hosting --project "$P")

echo "== 5. verify (next bridge batch within ~60 s, API cache 60 s)"
for i in 1 2 3 4; do
  sleep 60
  OUT=$(curl -s "https://pm1630-public.web.app/api/public?v=$(date +%s)" | DEV="$DEV" python3 -c '
import json,os,sys
raw=sys.stdin.read(); d=json.loads(raw); b=d.get("battery")
print("status:", d.get("status"), "| battery:", b)
print("device id in response:", os.environ["DEV"] in raw)
print("READY" if b and b.get("state") not in (None, "unknown") else "WAIT")')
  echo "$OUT"; echo "$OUT" | grep -q READY && break
done
echo "== 6. new revisions"
for s in pm1630-ingest pm1630-public; do
  echo "  $s: $(gcloud run services describe $s --region $R --project "$P" --format='value(status.latestReadyRevisionName)')"
done
echo "== DONE"
