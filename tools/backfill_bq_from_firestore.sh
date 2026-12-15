#!/usr/bin/env bash
# Open item 27 — backfill the BigQuery window lost on 2026-12-10/11 from the Firestore minute summaries.
# Run in Cloud Shell from the section clone:
#   bash tools/backfill_bq_from_firestore.sh <GCP_PROJECT_ID>            # preview only (no change)
#   bash tools/backfill_bq_from_firestore.sh <GCP_PROJECT_ID> --apply    # load the missing minutes
#
# What it does:
#   1. read-only: raw_batches schema, the minutes already in BigQuery for the window, and the Firestore
#      minute summaries (devices/<id>/minutes, database pm1630) for the same window (REST, no installs)
#   2. keeps only Firestore minutes that have no batch in BigQuery for that minute (safe to re-run)
#   3. --apply: one BigQuery LOAD job (not streaming, so rows are DML-editable at once, and free) with
#      source = 'backfill-firestore', readings = [] (the ~1 Hz raw readings for that window are gone —
#      only the per-minute summaries are restored), batch_ts = the minute's last reading time.
# Window default: 2026-12-11 00:00Z .. 2026-12-12 02:00Z (lost window was 2026-12-10 19:06 -> 12-11 ~18:50 CR).
# Never prints the device id (length only). Firestore minutes expire ~30 days after their time (~2027-01-10).
set -euo pipefail
P="${1:?usage: bash tools/backfill_bq_from_firestore.sh <GCP_PROJECT_ID> [--apply]}"
MODE="${2:-preview}"
FROM="${FROM:-2026-12-11T00:00:00Z}"
TO="${TO:-2026-12-12T02:00:00Z}"
T="$P:pm1630.raw_batches"
FB=$(echo "$FROM" | sed 's/T/ /;s/Z$/+00/'); TB=$(echo "$TO" | sed 's/T/ /;s/Z$/+00/')   # bq parameter format
W=$(mktemp -d)
cd "$(dirname "$0")/.."

echo "== 1. raw_batches schema (read-only)"
bq show --schema --format=json "$T" > "$W/schema.json"
python3 - "$W/schema.json" <<'EOF'
import json, sys
cols = {c["name"]: c for c in json.load(open(sys.argv[1]))}
need = ["batch_ts", "received_ts", "device_id", "source", "readings", "rate_min_uSvh", "rate_mean_uSvh",
        "rate_max_uSvh", "dose_increment_uSv", "n_readings"]
miss = [c for c in need if c not in cols]
if miss:
    sys.exit(f"STOP: columns missing in raw_batches: {miss}")
extra_required = [n for n, c in cols.items() if c.get("mode") == "REQUIRED" and n not in need]
if extra_required:
    sys.exit(f"STOP: REQUIRED columns this script does not fill: {extra_required}")
print("  ok:", " ".join(need), "| readings mode:", cols["readings"].get("mode"))
EOF

echo "== 2. device id (from Cloud Run pm1630-public, never printed)"
DEV=$(gcloud run services describe pm1630-public --region us-central1 --project "$P" --format=json \
  | python3 -c 'import json,sys;e=json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env",[]);print(next(x["value"] for x in e if x["name"]=="DEVICE_ID"))')
echo "  found (length ${#DEV})"

echo "== 3. minutes already in BigQuery for $FROM .. $TO (read-only)"
bq query --project_id="$P" --use_legacy_sql=false --format=csv --max_rows=100000 --quiet \
  --parameter="dev::$DEV" --parameter="f:TIMESTAMP:$FB" --parameter="t:TIMESTAMP:$TB" \
  'SELECT DISTINCT FORMAT_TIMESTAMP("%Y%m%d%H%M", batch_ts) AS m
   FROM `pm1630.raw_batches`
   WHERE batch_ts >= @f AND batch_ts < @t AND device_id = @dev' | tail -n +2 > "$W/bq_minutes.txt"
echo "  $(wc -l < "$W/bq_minutes.txt") minutes present"

echo "== 4. Firestore minute summaries + rows to load (read-only)"
TOKEN=$(gcloud auth print-access-token)
TOKEN="$TOKEN" P="$P" DEV="$DEV" FROM="$FROM" TO="$TO" W="$W" python3 <<'EOF'
import json, os, urllib.request
from datetime import datetime, timezone
P, DEV, W = os.environ["P"], os.environ["DEV"], os.environ["W"]
url = (f"https://firestore.googleapis.com/v1/projects/{P}/databases/pm1630/documents/devices/{DEV}:runQuery")
q = {"structuredQuery": {
    "from": [{"collectionId": "minutes"}],
    "where": {"compositeFilter": {"op": "AND", "filters": [
        {"fieldFilter": {"field": {"fieldPath": "ts"}, "op": "GREATER_THAN_OR_EQUAL", "value": {"timestampValue": os.environ["FROM"]}}},
        {"fieldFilter": {"field": {"fieldPath": "ts"}, "op": "LESS_THAN", "value": {"timestampValue": os.environ["TO"]}}}]}},
    "orderBy": [{"field": {"fieldPath": "ts"}}]}}
req = urllib.request.Request(url, data=json.dumps(q).encode(), headers={
    "Authorization": "Bearer " + os.environ["TOKEN"], "Content-Type": "application/json"})
res = json.load(urllib.request.urlopen(req, timeout=120))

def val(v):
    if "doubleValue" in v: return float(v["doubleValue"])
    if "integerValue" in v: return int(v["integerValue"])
    if "timestampValue" in v: return v["timestampValue"]
    if "booleanValue" in v: return v["booleanValue"]
    return None

have = set(open(f"{W}/bq_minutes.txt").read().split())
now = datetime.now(timezone.utc).isoformat()
docs = [r["document"] for r in res if "document" in r]
rows, skipped, bad = [], 0, 0
for d in docs:
    f = {k: val(v) for k, v in d.get("fields", {}).items()}
    ts = f.get("ts")
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        bad += 1; continue
    if t.strftime("%Y%m%d%H%M") in have:
        skipped += 1; continue
    if f.get("rate_mean_uSvh") is None:
        bad += 1; continue
    rows.append({"batch_ts": t.isoformat(), "received_ts": now, "device_id": DEV, "source": "backfill-firestore",
                 "readings": [], "rate_min_uSvh": f.get("rate_min_uSvh"), "rate_mean_uSvh": f.get("rate_mean_uSvh"),
                 "rate_max_uSvh": f.get("rate_max_uSvh"), "dose_increment_uSv": f.get("dose_increment_uSv"),
                 "n_readings": f.get("n_readings")})
with open(f"{W}/rows.json", "w") as o:
    for r in rows:
        o.write(json.dumps(r) + "\n")
print(f"  Firestore minutes in window: {len(docs)} | already in BigQuery: {skipped} | unusable: {bad} | TO LOAD: {len(rows)}")
if rows:
    inc = sum(r["dose_increment_uSv"] or 0 for r in rows)
    print(f"  first {rows[0]['batch_ts']}  last {rows[-1]['batch_ts']}  dose sum {inc:.4f} uSv  readings represented {sum(r['n_readings'] or 0 for r in rows)}")
EOF

N=$(wc -l < "$W/rows.json")
if [ "$MODE" != "--apply" ]; then
  echo "== PREVIEW ONLY — nothing changed. Re-run with --apply to load $N rows."; exit 0
fi
[ "$N" -gt 0 ] || { echo "== nothing to load"; exit 0; }

echo "== 5. LOAD $N rows into raw_batches (append, table schema kept)"
bq load --project_id="$P" --source_format=NEWLINE_DELIMITED_JSON --noreplace "$T" "$W/rows.json"

echo "== 6. verify"
bq query --project_id="$P" --use_legacy_sql=false --quiet \
  --parameter="f:TIMESTAMP:$FB" --parameter="t:TIMESTAMP:$TB" \
  'SELECT source, COUNT(*) AS batches, MIN(batch_ts) AS first, MAX(batch_ts) AS last,
          ROUND(SUM(dose_increment_uSv), 4) AS dose_uSv
   FROM `pm1630.raw_batches` WHERE batch_ts >= @f AND batch_ts < @t GROUP BY source ORDER BY first'
echo "== DONE"
