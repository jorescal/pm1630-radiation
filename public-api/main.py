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
"""
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import Flask, jsonify
from google.cloud import firestore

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

app = Flask(__name__)
fs = firestore.Client(project=PROJECT, database=FS_DB)
_lock = threading.Lock()
_cache = {"minutes": {}, "last_ts": None, "body": None, "at": 0.0}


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


def _build(now):
    cfg = fs.collection("config").document("public").get()
    cfg = cfg.to_dict() if cfg.exists else {}
    if cfg.get("public_enabled") is not True:
        return {"enabled": False, "generated_at": now.isoformat()}
    read = _refresh_minutes(now)
    dev = fs.collection("devices").document(DEVICE_ID).get().to_dict() or {}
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
    log.info("built: %d new minute docs read, %d buckets, status=%s", read, len(series), status)
    return {
        "enabled": True,
        "label": cfg.get("label") or "PM1630 test unit",
        "status": status,
        "reading_age_s": round(age) if age is not None else None,
        "rate_now_uSvh": round(dev["rate_mean_1m_uSvh"], 4) if dev.get("rate_mean_1m_uSvh") is not None else None,
        "dose_today_uSv": round(sum(m.get("dose_increment_uSv") or 0.0 for m in today), 4),
        "today_minutes": len(today),
        "series_15min": series,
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
