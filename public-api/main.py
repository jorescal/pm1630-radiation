"""
pm1630-public - Cloud Run service (project {{GCP_PROJECT_ID}}, us-central1), dashboard phase P6.

Serves ONE aggregated, cached JSON document for the public page (Firebase Hosting site
`pm1630-public`, rewrite /api/** -> this service). Read-only on Firestore database `pm1630`.

Public page rules (pm1630-radiation-sensor.md -> Public page rules):
  - shows: collector online/offline/stale, reading age, current dose rate (1-min mean),
    24 h chart in 15-min buckets, dose received today (America/Costa_Rica day);
  - never: device id/serial, MACs, IPs, collector or AP names, battery, location;
  - off switch: Firestore config/public {public_enabled: bool, label: str}. Missing doc or
    public_enabled != true -> {"enabled": false} (HTTP 200, page shows "not published").
Cost guard: the last 25 h of minute summaries are kept in memory and only minutes newer than
the cached ones are read on refresh (first request reads ~1,500 docs, later ones ~1-2);
responses carry Cache-Control max-age/s-maxage 60 so the Hosting CDN absorbs viewers.
Run with --max-instances 1 so there is one cache. Values are spot-validated, not calibrated.

Long-range charts (added 2026-12-12): 30 days of 1-hour and 3 months (90 days) of 6-hour
averages come from BigQuery pm1630.raw_batches (Firestore minutes expire after 30 days).
One query, reading only the per-batch summary columns (never the nested `readings` array),
partition-pruned on batch_ts, duplicate batches collapsed, refreshed at most every
LONG_REFRESH_S (15 min) and only while someone requests the page; maximum_bytes_billed caps
a runaway scan. Needs SA pm1630-public: roles/bigquery.dataViewer on dataset pm1630 only +
roles/bigquery.jobUser on the project. If BigQuery fails, the last good long series is kept
and the 24 h view is unaffected.
"""
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import Flask, jsonify
from google.cloud import bigquery, firestore

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("pm1630-public")

PROJECT = os.environ["GCP_PROJECT"]
FS_DB = os.environ.get("FIRESTORE_DB", "pm1630")
DEVICE_ID = os.environ["DEVICE_ID"]                      # never returned to clients
LOCAL_TZ = ZoneInfo(os.environ.get("LOCAL_TZ", "America/Costa_Rica"))
STALE_S = int(os.environ.get("STALE_S", "180"))
REFRESH_S = int(os.environ.get("REFRESH_S", "60"))
BUCKET_MIN = 15
WINDOW_H = 24
BQ_TABLE = os.environ.get("BQ_TABLE", f"{PROJECT}.pm1630.raw_batches")
LONG_REFRESH_S = int(os.environ.get("LONG_REFRESH_S", "900"))
BQ_MAX_BYTES = int(os.environ.get("BQ_MAX_BYTES", str(500 * 1024 * 1024)))
LONG_SERIES = {  # key -> (days, bucket hours)
    "series_30d_1h": (30, 1),
    "series_90d_6h": (90, 6),
}

app = Flask(__name__)
fs = firestore.Client(project=PROJECT, database=FS_DB)
_lock = threading.Lock()
bq = bigquery.Client(project=PROJECT)
_cache = {"minutes": {}, "last_ts": None, "body": None, "at": 0.0,
          "long": None, "long_at": 0.0}

# Buckets are aligned to local time (America/Costa_Rica has no DST, so 6 h buckets are
# 00-06, 06-12, 12-18, 18-24 local every day). Duplicate Pub/Sub deliveries of the same batch
# are collapsed by (batch_ts) before averaging.
_LONG_SQL = f"""
WITH b AS (
  SELECT batch_ts,
         ANY_VALUE(rate_mean_uSvh) AS rate_mean, ANY_VALUE(rate_max_uSvh) AS rate_max,
         ANY_VALUE(dose_increment_uSv) AS dose
  FROM `{BQ_TABLE}`
  WHERE device_id = @device AND batch_ts >= @since AND rate_mean_uSvh IS NOT NULL
  GROUP BY batch_ts
),
k AS (
  SELECT *, TIMESTAMP_TRUNC(batch_ts, DAY, @tz) AS day_start,
         EXTRACT(HOUR FROM batch_ts AT TIME ZONE @tz) AS h
  FROM b
)
SELECT 'series_30d_1h' AS series, TIMESTAMP_TRUNC(batch_ts, HOUR, @tz) AS t,
       AVG(rate_mean) AS rate_mean, MAX(rate_max) AS rate_max, SUM(dose) AS dose, COUNT(*) AS minutes
FROM k WHERE batch_ts >= @since30 GROUP BY t
UNION ALL
SELECT 'series_90d_6h', TIMESTAMP_ADD(day_start, INTERVAL DIV(h, 6) * 6 HOUR) AS t,
       AVG(rate_mean), MAX(rate_max), SUM(dose), COUNT(*)
FROM k GROUP BY t
ORDER BY series, t
"""


def _refresh_long(now):
    """Re-run the BigQuery long-range query if the cached result is older than LONG_REFRESH_S."""
    if _cache["long"] is not None and time.monotonic() - _cache["long_at"] < LONG_REFRESH_S:
        return
    since90 = now - timedelta(days=LONG_SERIES["series_90d_6h"][0])
    since30 = now - timedelta(days=LONG_SERIES["series_30d_1h"][0])
    cfg = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("device", "STRING", DEVICE_ID),
            bigquery.ScalarQueryParameter("since", "TIMESTAMP", since90),
            bigquery.ScalarQueryParameter("since30", "TIMESTAMP", since30),
            bigquery.ScalarQueryParameter("tz", "STRING", str(LOCAL_TZ)),
        ],
        maximum_bytes_billed=BQ_MAX_BYTES, use_query_cache=True)
    try:
        job = bq.query(_LONG_SQL, job_config=cfg)
        out = {k: [] for k in LONG_SERIES}
        for r in job.result(timeout=60):
            out[r["series"]].append({
                "t": r["t"].isoformat(), "rate_mean_uSvh": round(r["rate_mean"], 4),
                "rate_max_uSvh": round(r["rate_max"] or 0.0, 4),
                "dose_uSv": round(r["dose"] or 0.0, 5), "minutes": r["minutes"]})
        _cache["long"], _cache["long_at"] = out, time.monotonic()
        log.info("long series refreshed: %s, %s bytes billed",
                 {k: len(v) for k, v in out.items()}, job.total_bytes_billed)
    except Exception:
        log.exception("long series query failed; keeping previous result")
        _cache["long_at"] = time.monotonic() - LONG_REFRESH_S + 120   # retry in ~2 min


def _refresh_minutes(now):
    """Incrementally load minute summaries for the last 25 h into memory."""
    since = now - timedelta(hours=WINDOW_H + 1)
    start = _cache["last_ts"] if _cache["last_ts"] and _cache["last_ts"] > since else since
    q = (fs.collection("devices").document(DEVICE_ID).collection("minutes")
         .where(filter=firestore.FieldFilter("ts", ">", start)).order_by("ts").limit(2000))
    n = 0
    for d in q.stream():
        m = d.to_dict(); n += 1
        _cache["minutes"][d.id] = {k: m.get(k) for k in ("ts", "rate_mean_uSvh", "rate_max_uSvh", "dose_increment_uSv")}
        if _cache["last_ts"] is None or m["ts"] > _cache["last_ts"]:
            _cache["last_ts"] = m["ts"]
    for k in [k for k, v in _cache["minutes"].items() if v["ts"] < since]:
        del _cache["minutes"][k]
    return n


ANOMALY_LABEL = {"rate_above_normal": "Dose rate above its normal level", "drift": "Slow change from the normal level",
                 "stuck_sensor": "Sensor output frozen", "dose_reset": "Dose counter reset on the device",
                 "dose_jump": "Dose counter jumped more than the rate explains"}


def _anomaly_spans(now):
    """Last 24 h of anomaly alarms -> spans [{anomaly, label, start, end}] (end None = still active) and
    one-off points. Only types and times are published — never device ids or details."""
    since = now - timedelta(hours=24)
    spans, points, open_ = [], [], {}
    try:
        docs = fs.collection("alarms").where("ts", ">=", since - timedelta(hours=24)).order_by("ts").stream()
        for d in docs:
            a = d.to_dict()
            if a.get("device_id") != DEVICE_ID or not str(a.get("type", "")).startswith("anomaly_"):
                continue
            kind, name, ts = a.get("anomaly_kind"), a.get("anomaly"), a["ts"]
            if kind == "start":
                open_[name] = ts
            elif kind == "clear" and name in open_:
                st = open_.pop(name)
                if ts >= since:
                    spans.append({"anomaly": name, "label": ANOMALY_LABEL.get(name, name), "start": max(st, since).isoformat(), "end": ts.isoformat()})
            elif kind == "point" and ts >= since:
                points.append({"anomaly": name, "label": ANOMALY_LABEL.get(name, name), "t": ts.isoformat()})
        for name, st in open_.items():
            spans.append({"anomaly": name, "label": ANOMALY_LABEL.get(name, name), "start": max(st, since).isoformat(), "end": None})
    except Exception as e:
        log.error("anomaly spans failed: %s", e)
    return spans, points


def _build(now):
    cfg = fs.collection("config").document("public").get()
    cfg = cfg.to_dict() if cfg.exists else {}
    if cfg.get("public_enabled") is not True:
        return {"enabled": False, "generated_at": now.isoformat()}
    read = _refresh_minutes(now)
    dev = fs.collection("devices").document(DEVICE_ID).get().to_dict() or {}
    spans, points = _anomaly_spans(now)
    seen = dev.get("last_seen")
    age = (now - seen).total_seconds() if seen else None
    status = "offline" if dev.get("status") == "offline" else ("stale" if age is None or age > STALE_S else "online")

    t0 = now - timedelta(hours=WINDOW_H)
    buckets = {}
    for m in _cache["minutes"].values():
        if m["ts"] < t0 or m.get("rate_mean_uSvh") is None:
            continue
        b = m["ts"].replace(minute=m["ts"].minute - m["ts"].minute % BUCKET_MIN, second=0, microsecond=0)
        x = buckets.setdefault(b, {"sum": 0.0, "n": 0, "max": 0.0, "dose": 0.0})
        x["sum"] += m["rate_mean_uSvh"]; x["n"] += 1
        x["max"] = max(x["max"], m.get("rate_max_uSvh") or 0.0)
        x["dose"] += m.get("dose_increment_uSv") or 0.0
    series = [{"t": b.isoformat(), "rate_mean_uSvh": round(v["sum"] / v["n"], 4),
               "rate_max_uSvh": round(v["max"], 4), "dose_uSv": round(v["dose"], 5), "minutes": v["n"]}
              for b, v in sorted(buckets.items())]

    local_midnight = now.astimezone(LOCAL_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    today = [m for m in _cache["minutes"].values() if m["ts"] >= local_midnight]
    _refresh_long(now)
    long = _cache["long"] or {}
    log.info("built: %d new minute docs read, %d buckets, status=%s", read, len(series), status)
    return {
        "enabled": True,
        "label": cfg.get("label") or "PM1630 test unit",
        "status": status,
        "reading_age_s": round(age) if age is not None else None,
        "rate_now_uSvh": round(dev["rate_mean_1m_uSvh"], 4) if dev.get("rate_mean_1m_uSvh") is not None else None,
        # device health (added 2026-12-16 at the user's request): battery % + alarm state from pm1630-ingest
        "battery": {
            "pct": dev.get("battery_pct"),
            "state": dev.get("battery_state") or "unknown",
            "low_pct": dev.get("battery_low_pct", 20), "critical_pct": dev.get("battery_critical_pct", 10),
        } if dev.get("battery_pct") is not None else None,
        # behavioural anomalies (2026-12-19): what is active now + 24 h of spans / one-off points for the chart
        "anomaly": {
            "active": [{"anomaly": a, "label": ANOMALY_LABEL.get(a, a)} for a in (dev.get("anomalies_active") or [])],
            "spans_24h": spans, "points_24h": points,
        },
        # radiation level vs the project's POC thresholds (2026-12-18): normal / rate_warning / rate_high
        "radiation": {
            "state": dev.get("alarm_state") or "normal",
            "warn_uSvh": dev.get("rate_warn_uSvh"), "alarm_uSvh": dev.get("rate_alarm_uSvh"),
        },
        "dose_today_uSv": round(sum(m.get("dose_increment_uSv") or 0.0 for m in today), 4),
        "today_minutes": len(today),
        "series_15min": series,
        # null = not available right now (BigQuery error before the first good result)
        "series_30d_1h": long.get("series_30d_1h"),
        "series_90d_6h": long.get("series_90d_6h"),
        "generated_at": now.isoformat(),
        "notice": "Proof of concept - device decode reverse-engineered, not calibrated; not for safety decisions.",
    }


@app.get("/api/public")
@app.get("/v1/public")
def public():
    now = datetime.now(timezone.utc)
    with _lock:
        if _cache["body"] is None or time.monotonic() - _cache["at"] >= REFRESH_S:
            try:
                _cache["body"] = _build(now)
                _cache["at"] = time.monotonic()
            except Exception:
                log.exception("build failed")
                if _cache["body"] is None:
                    return jsonify(error="temporarily unavailable"), 503
        body = _cache["body"]
    resp = jsonify(body)
    resp.headers["Cache-Control"] = f"public, max-age={REFRESH_S}, s-maxage={REFRESH_S}"
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


@app.get("/health")
def health():
    return jsonify(ok=True)
