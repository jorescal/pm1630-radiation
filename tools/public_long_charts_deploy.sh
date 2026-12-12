#!/usr/bin/env bash
# One-shot rollout of the public page's 30-day / 3-month charts (2026-12-12).
# Run in Cloud Shell from the section clone:  bash tools/public_long_charts_deploy.sh <GCP_PROJECT_ID>
# Steps: read-only checks -> free dry run of the exact deployed query -> two read-only grants for
# SA pm1630-public (BigQuery dataViewer on dataset pm1630 only, jobUser on the project) -> deploy
# Cloud Run pm1630-public (keeps env, SA, limits) + Hosting -> verify the public JSON.
# Stops before any change if a check fails. Never prints the device id (length only).
set -euo pipefail
P="${1:?usage: bash tools/public_long_charts_deploy.sh <GCP_PROJECT_ID>}"
SA="pm1630-public@$P.iam.gserviceaccount.com"
cd "$(dirname "$0")/.."
grep -q series_90d_6h public-api/main.py || { echo "STOP: new code not present (git pull)"; exit 1; }

echo "== 1. raw_batches summary columns (read-only)"
COLS=$(bq show --schema --format=json "$P:pm1630.raw_batches" | python3 -c 'import json,sys;print(" ".join(c["name"] for c in json.load(sys.stdin)))')
for c in batch_ts device_id rate_mean_uSvh rate_max_uSvh dose_increment_uSv; do
  case " $COLS " in *" $c "*) echo "  ok $c";; *) echo "STOP: column $c missing"; exit 1;; esac
done

echo "== 2. current service + SA roles (read-only)"
DEV=$(gcloud run services describe pm1630-public --region us-central1 --project "$P" --format=json \
  | python3 -c 'import json,sys;e=json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env",[]);print(next(x["value"] for x in e if x["name"]=="DEVICE_ID"))')
echo "  DEVICE_ID found (length ${#DEV})"
gcloud projects get-iam-policy "$P" --flatten="bindings[].members" \
  --filter="bindings.members:serviceAccount:$SA" --format="value(bindings.role)"

echo "== 3. dry run of the exact deployed query (free)"
SQL=$(P="$P" python3 -c '
import os, re
s = open("public-api/main.py").read()
q = re.search(r"_LONG_SQL = f\"\"\"(.*?)\"\"\"", s, re.S).group(1)
print(q.replace("{BQ_TABLE}", os.environ["P"] + ".pm1630.raw_batches"))')
S90=$(date -u -d '90 days ago' '+%Y-%m-%d %H:%M:%S+00'); S30=$(date -u -d '30 days ago' '+%Y-%m-%d %H:%M:%S+00')
bq query --project_id="$P" --use_legacy_sql=false --dry_run \
  --parameter="device::$DEV" --parameter="since:TIMESTAMP:$S90" \
  --parameter="since30:TIMESTAMP:$S30" --parameter="tz::America/Costa_Rica" "$SQL"

echo "== 4. grants (dataset-only read + job runner)"
bq query --project_id="$P" --use_legacy_sql=false --location=US \
  "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`$P.pm1630\` TO \"serviceAccount:$SA\""
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/bigquery.jobUser --condition=None --quiet --format="value(etag)" >/dev/null
echo "  granted"

echo "== 5. deploy (env, SA and limits are kept)"
gcloud run deploy pm1630-public --source public-api --region us-central1 --project "$P" --max-instances 1 --quiet
(cd public-page && firebase deploy --only hosting --project "$P")

echo "== 6. verify (retries up to 6 min while IAM propagates)"
for i in 1 2 3 4 5 6; do
  sleep 60
  OUT=$(curl -s "https://pm1630-public.web.app/api/public?v=$(date +%s)" | DEV="$DEV" python3 -c '
import json,os,sys
raw=sys.stdin.read(); d=json.loads(raw)
f=lambda k:(len(d[k]), d[k][0]["t"] if d[k] else None) if d.get(k) is not None else None
print("keys:",sorted(d)); print("24h:",f("series_15min")," 30d:",f("series_30d_1h")," 3m:",f("series_90d_6h"))
print("device id in response:", os.environ["DEV"] in raw)
print("READY" if d.get("series_30d_1h") is not None else "WAIT")')
  echo "$OUT"; echo "$OUT" | grep -q READY && break
done
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="pm1630-public" AND textPayload:"long series"' \
  --project "$P" --freshness=15m --limit 3 --format='value(timestamp,textPayload)'
echo "== done"
