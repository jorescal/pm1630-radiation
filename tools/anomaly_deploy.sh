#!/usr/bin/env bash
# Behavioural anomaly alerts (2026-12-19): ingest/anomaly.py in pm1630-ingest, anomaly block in pm1630-public,
# public page (anomaly line, shaded 24 h spans, in-range WARNING/ALARM lines) and dashboard note.
# Run in Cloud Shell from the section clone:  bash tools/anomaly_deploy.sh <GCP_PROJECT_ID>
set -euo pipefail
P="${1:?usage: bash tools/anomaly_deploy.sh <GCP_PROJECT_ID>}"
R=us-central1
cd "$(dirname "$0")/.."
grep -q "import anomaly" ingest/main.py && grep -q '"anomaly":' public-api/main.py || { echo "STOP: git pull"; exit 1; }
python3 ingest/test_anomaly.py | tail -1

echo "== 1. deploy pm1630-ingest"
gcloud run deploy pm1630-ingest --source ingest --region $R --project "$P" --quiet 2>&1 | grep -E "Service \[|ERROR"
echo "== 2. deploy pm1630-public"
gcloud run deploy pm1630-public --source public-api --region $R --project "$P" --max-instances 1 --quiet 2>&1 | grep -E "Service \[|ERROR"
echo "== 3. Hosting: public page + dashboard"
(cd public-page && firebase deploy --only hosting --project "$P" 2>&1 | grep -E "Deploy complete|Error")
(cd dashboard && firebase deploy --only hosting --project "$P" 2>&1 | grep -E "Deploy complete|Error")
echo "== 4. verify (next batch ~60 s + API cache 60 s)"
for i in 1 2 3 4; do
  sleep 60
  OUT=$(curl -s "https://pm1630-public.web.app/api/public?v=$(date +%s)" | python3 -c '
import json,sys; d=json.load(sys.stdin); a=d.get("anomaly")
print("   status", d.get("status"), "| rate", d.get("rate_now_uSvh"), "| anomaly", json.dumps(a)[:300])
print("READY" if a is not None else "WAIT")')
  echo "$OUT"; echo "$OUT" | grep -q READY && break
done
echo "== 5. ingest log: baseline seeding + anomaly alarms since deploy"
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="pm1630-ingest" AND (textPayload:"anomaly" OR textPayload:"ALARM anomaly")' \
  --project "$P" --freshness=15m --limit 10 --format='value(timestamp,textPayload)' | cut -c1-200
echo "== DONE"
