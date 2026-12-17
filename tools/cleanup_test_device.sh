#!/usr/bin/env bash
# Open item 28 — remove the 2026-10-08 ingest test data for device id "test-device".
# Run in Cloud Shell from the section clone:
#   bash tools/cleanup_test_device.sh <GCP_PROJECT_ID>            # preview only (counts, no change)
#   bash tools/cleanup_test_device.sh <GCP_PROJECT_ID> --apply    # delete
# Touches only dataset pm1630 (raw_batches, alarms) and Firestore database pm1630
# (devices/test-device + its minutes, alarms with device_id test-device). The real device is never matched.
set -euo pipefail
P="${1:?usage: bash tools/cleanup_test_device.sh <GCP_PROJECT_ID> [--apply]}"
MODE="${2:-preview}"
D=test-device
Q() { bq query --project_id="$P" --use_legacy_sql=false --format=csv --quiet "$@" 2>/dev/null | tail -n +2; }
FS="https://firestore.googleapis.com/v1/projects/$P/databases/pm1630/documents"
TOKEN=$(gcloud auth print-access-token)
H=(-s -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json")

echo "== 1. BigQuery (read-only)"
echo "  raw_batches rows: $(Q "SELECT COUNT(*) FROM \`pm1630.raw_batches\` WHERE device_id='$D' AND batch_ts >= '2026-01-01'")"
echo "  alarms rows:      $(Q "SELECT COUNT(*) FROM \`pm1630.alarms\` WHERE device_id='$D'" || echo n/a)"
echo "  other devices:    $(Q "SELECT STRING_AGG(DISTINCT IF(device_id='$D', NULL, 'real-device'), ',') FROM \`pm1630.raw_batches\` WHERE batch_ts >= '2026-01-01'")"

echo "== 2. Firestore (read-only)"
DOC=$(curl "${H[@]}" -o /dev/null -w '%{http_code}' "$FS/devices/$D")
MIN=$(curl "${H[@]}" "$FS/devices/$D/minutes?pageSize=300&mask.fieldPaths=ts" | python3 -c 'import json,sys;print("\n".join(d["name"] for d in json.load(sys.stdin).get("documents",[])))')
ALM=$(curl "${H[@]}" -X POST "$FS:runQuery" -d "{\"structuredQuery\":{\"from\":[{\"collectionId\":\"alarms\"}],\"where\":{\"fieldFilter\":{\"field\":{\"fieldPath\":\"device_id\"},\"op\":\"EQUAL\",\"value\":{\"stringValue\":\"$D\"}}}}}" \
  | python3 -c 'import json,sys;print("\n".join(r["document"]["name"] for r in json.load(sys.stdin) if "document" in r))')
echo "  devices/$D: HTTP $DOC (200 = exists)"
echo "  minutes docs: $(printf '%s' "$MIN" | grep -c . || true)   alarm docs: $(printf '%s' "$ALM" | grep -c . || true)"

if [ "$MODE" != "--apply" ]; then echo "== PREVIEW ONLY — nothing changed. Re-run with --apply."; exit 0; fi

echo "== 3. delete"
bq query --project_id="$P" --use_legacy_sql=false --quiet "DELETE FROM \`pm1630.raw_batches\` WHERE device_id='$D' AND batch_ts >= '2026-01-01'" 2>&1 | grep -v -i warn | tail -2
bq query --project_id="$P" --use_legacy_sql=false --quiet "DELETE FROM \`pm1630.alarms\` WHERE device_id='$D'" 2>&1 | grep -v -i warn | tail -2 || true
for n in $MIN $ALM; do curl "${H[@]}" -X DELETE -o /dev/null -w "  deleted ${n##*/documents/} %{http_code}\n" "https://firestore.googleapis.com/v1/$n"; done
[ "$DOC" = 200 ] && curl "${H[@]}" -X DELETE -o /dev/null -w "  deleted devices/$D %{http_code}\n" "$FS/devices/$D"

echo "== 4. verify"
echo "  raw_batches rows left: $(Q "SELECT COUNT(*) FROM \`pm1630.raw_batches\` WHERE device_id='$D' AND batch_ts >= '2026-01-01'")"
echo "  devices/$D: HTTP $(curl "${H[@]}" -o /dev/null -w '%{http_code}' "$FS/devices/$D") (404 = gone)"
echo "== DONE"
