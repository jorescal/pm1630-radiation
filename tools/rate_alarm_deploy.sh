#!/usr/bin/env bash
# Radiation dose-rate alarm levels (2026-12-18): WARNING 0.4 µSv/h, ALARM 20 µSv/h — chosen by the project owner
# for the POC (≈3× background per Health Physics Society guidance; US NRC 10 CFR 20.1301(a)(2) unrestricted area
# 0.02 mSv in any one hour). Not regulatory investigation levels.
# Run in Cloud Shell from the section clone:  bash tools/rate_alarm_deploy.sh <GCP_PROJECT_ID>
set -euo pipefail
P="${1:?usage: bash tools/rate_alarm_deploy.sh <GCP_PROJECT_ID>}"
R=us-central1
cd "$(dirname "$0")/.."
grep -q rate_level ingest/main.py && grep -q '"radiation":' public-api/main.py || { echo "STOP: git pull"; exit 1; }
FS="https://firestore.googleapis.com/v1/projects/$P/databases/pm1630/documents"

echo "== 1. current config/thresholds (read-only)"
curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" "$FS/config/thresholds" | python3 -c '
import json,sys; d=json.load(sys.stdin); print("  ", json.dumps(d.get("fields", "(no doc)"))[:400])'

echo "== 2. deploy pm1630-ingest (3-level rate alarm)"
gcloud run deploy pm1630-ingest --source ingest --region $R --project "$P" --quiet 2>&1 | grep -E "Service \[|ERROR"
echo "== 3. deploy pm1630-public (radiation state in the JSON)"
gcloud run deploy pm1630-public --source public-api --region $R --project "$P" --max-instances 1 --quiet 2>&1 | grep -E "Service \[|ERROR"
echo "== 4. set thresholds (merge, other keys untouched)"
curl -s -X PATCH -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" \
  "$FS/config/thresholds?updateMask.fieldPaths=default.rate_uSvh_warn&updateMask.fieldPaths=default.rate_uSvh_max&updateMask.fieldPaths=default.rate_source&updateMask.fieldPaths=default.rate_set_at" \
  -d '{"fields":{"default":{"mapValue":{"fields":{
        "rate_uSvh_warn":{"doubleValue":0.4},"rate_uSvh_max":{"doubleValue":20},
        "rate_source":{"stringValue":"Project owner choice for the POC (2026-12-18): warning ~3x background (Health Physics Society guidance); alarm = US NRC 10 CFR 20.1301(a)(2) 0.02 mSv in any one hour. Not regulatory investigation levels."},
        "rate_set_at":{"timestampValue":"2026-12-18T00:00:00Z"}}}}}}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); f=d["fields"]["default"]["mapValue"]["fields"]; print("   warn", f["rate_uSvh_warn"], "| alarm", f["rate_uSvh_max"])'
echo "== 5. deploy public page + dashboard (Hosting)"
(cd public-page && firebase deploy --only hosting --project "$P" 2>&1 | grep -E "Deploy complete|Error")
(cd dashboard && firebase deploy --only hosting --project "$P" 2>&1 | grep -E "Deploy complete|Error")
echo "== 6. verify (thresholds cached 60 s in ingest + next batch + API cache 60 s)"
for i in 1 2 3 4; do
  sleep 60
  OUT=$(curl -s "https://pm1630-public.web.app/api/public?v=$(date +%s)" | python3 -c '
import json,sys; d=json.load(sys.stdin); r=d.get("radiation") or {}
print("   status", d.get("status"), "| rate", d.get("rate_now_uSvh"), "| radiation", r)
print("READY" if r.get("alarm_uSvh") == 20 and r.get("warn_uSvh") == 0.4 else "WAIT")')
  echo "$OUT"; echo "$OUT" | grep -q READY && break
done
echo "== DONE"
