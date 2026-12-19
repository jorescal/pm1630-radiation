"""
pm1630-ingest - Cloud Run service (project {{GCP_PROJECT_ID}}, us-central1).

Receives 60 s batches of PM1630 readings from collectors (gcp-bridge in the lab now,
phones later), then:
  - publishes the full batch to Pub/Sub `pm1630-readings` -> BigQuery pm1630.raw_batches
  - updates Firestore (database `pm1630`): devices/{id} live state + minutes/{yyyyMMddHHmm}
  - evaluates thresholds from Firestore config/thresholds (none configured = no radiation alarms)
  - evaluates the device battery: LOW <= 20 %, CRITICAL <= 10 % (user-chosen 2026-12-16, no vendor-documented
    level found; overridable per device in config/thresholds as battery_low_pct / battery_critical_pct);
    one battery_low / battery_critical alarm per downward crossing, recovery needs a 5-point margin
  - writes alarms to Firestore alarms/{id} and publishes them to `pm1630-alarms`

Auth: per-collector bearer token from Secret Manager (env TOKEN_<COLLECTOR>), each collector
limited to the device ids in env DEVICES_<COLLECTOR> (separator "|").
Decode values are spot-validated, not calibrated - see pm1630-radiation-sensor.md.
"""
import hmac
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import anomaly
from flask import Flask, jsonify, request
from google.cloud import firestore, pubsub_v1

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("pm1630-ingest")

PROJECT = os.environ["GCP_PROJECT"]
FS_DB = os.environ.get("FIRESTORE_DB", "pm1630")
TOPIC_READINGS = os.environ.get("TOPIC_READINGS", "pm1630-readings")
TOPIC_ALARMS = os.environ.get("TOPIC_ALARMS", "pm1630-alarms")
MAX_SKEW_S = int(os.environ.get("MAX_SKEW_S", "300"))
MINUTE_TTL_DAYS = int(os.environ.get("MINUTE_TTL_DAYS", "30"))

# TOKEN_PI_PM1630=<secret>  ->  collector "pi-pm1630"
TOKENS = {k[len("TOKEN_"):].lower().replace("_", "-"): v.strip()
          for k, v in os.environ.items() if k.startswith("TOKEN_") and v.strip()}
ALLOWED = {c: {d.strip() for d in os.environ.get("DEVICES_" + c.upper().replace("-", "_"), "").split("|") if d.strip()}
           for c in TOKENS}

app = Flask(__name__)
publisher = pubsub_v1.PublisherClient()
fs = firestore.Client(project=PROJECT, database=FS_DB)
TOPIC_R = publisher.topic_path(PROJECT, TOPIC_READINGS)
TOPIC_A = publisher.topic_path(PROJECT, TOPIC_ALARMS)

_threshold_cache = {"at": 0.0, "doc": {}}

BATTERY_LOW_PCT = float(os.environ.get("BATTERY_LOW_PCT", "20"))
BATTERY_CRITICAL_PCT = float(os.environ.get("BATTERY_CRITICAL_PCT", "10"))
BATTERY_HYSTERESIS = float(os.environ.get("BATTERY_HYSTERESIS", "5"))
_BATT_ORDER = {"ok": 0, "low": 1, "critical": 2}
_RATE_ORDER = {"normal": 0, "rate_warning": 1, "rate_high": 2}
RATE_CLEAR_FRACTION = float(os.environ.get("RATE_CLEAR_FRACTION", "0.9"))


def rate_level(rate, prev, warn, high, clear=RATE_CLEAR_FRACTION):
    """normal / rate_warning / rate_high from a batch's max dose rate. Worse levels apply at once; a better level
    needs the rate below clear x the level being left (no flapping at the edge). A level set to None is off."""
    prev = prev if prev in _RATE_ORDER else "normal"
    def lvl(f):
        if high is not None and rate > high * f:
            return "rate_high"
        if warn is not None and rate > warn * f:
            return "rate_warning"
        return "normal"
    raw = lvl(1.0)
    if _RATE_ORDER[raw] >= _RATE_ORDER[prev]:
        return raw
    eased = lvl(clear)
    return eased if _RATE_ORDER[eased] < _RATE_ORDER[prev] else prev


def battery_state(pct, prev, low, crit, hyst=BATTERY_HYSTERESIS):
    """ok / low / critical. Worse states apply at once; a better state needs pct above its threshold + hyst.
    pct <= 0 or missing = unknown (phones may not report battery) -> keep the previous state."""
    prev = prev if prev in _BATT_ORDER else "ok"
    if pct is None or pct <= 0:
        return prev
    raw = "critical" if pct <= crit else "low" if pct <= low else "ok"
    if _BATT_ORDER[raw] >= _BATT_ORDER[prev]:
        return raw
    eased = "critical" if pct <= crit + hyst else "low" if pct <= low + hyst else "ok"
    return eased if _BATT_ORDER[eased] < _BATT_ORDER[prev] else prev


def authenticate():
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        return None
    tok = h[7:].strip()
    for collector, secret in TOKENS.items():
        if hmac.compare_digest(tok.encode(), secret.encode()):
            return collector
    return None


def to_dt(v):
    if isinstance(v, (int, float)):
        if v > 1e14:
            return datetime.fromtimestamp(v / 1e6, timezone.utc)
        if v > 1e11:
            return datetime.fromtimestamp(v / 1e3, timezone.utc)
        return datetime.fromtimestamp(v, timezone.utc)
    dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def us(dt):
    return int(dt.timestamp() * 1_000_000)


def thresholds_for(device):
    """config/thresholds: {"default": {...}, "devices": {"<id>": {...}}}.
    Keys: rate_uSvh_warn, rate_uSvh_max (numbers, µSv/h). Missing/None = that level is off (never invented here).
    2026-12-18: default {rate_uSvh_warn: 0.4, rate_uSvh_max: 20} chosen by the project owner for the POC
    (≈3× background per HPS guidance; NRC 10 CFR 20.1301 unrestricted-area 0.02 mSv in any one hour)."""
    if time.time() - _threshold_cache["at"] > 60:
        snap = fs.collection("config").document("thresholds").get()
        _threshold_cache["doc"] = (snap.to_dict() or {}) if snap.exists else {}
        _threshold_cache["at"] = time.time()
    doc = _threshold_cache["doc"]
    out = dict(doc.get("default") or {})
    out.update((doc.get("devices") or {}).get(device) or {})
    return out


def raise_alarm(device, collector, a_type, ts, value=None, threshold=None, details=None, extra=None):
    alarm_id = uuid.uuid4().hex
    rec = {"alarm_id": alarm_id, "ts": ts, "device_id": device, "type": a_type, "value": value,
           "threshold": threshold, "source": collector, "details": details, **(extra or {})}
    fs.collection("alarms").document(alarm_id).set({**rec, "acknowledged": False, "acknowledged_by": None})
    publisher.publish(TOPIC_A, json.dumps({**rec, "ts": us(ts)}).encode()).result(timeout=30)
    log.warning("ALARM %s device=%s value=%s threshold=%s", a_type, device, value, threshold)
    return alarm_id


def seed_anomaly_state(dev_ref, until):
    """First run only: build the anomaly baseline from the last 24 h of minute summaries (no alarms raised)."""
    state = None
    try:
        docs = (dev_ref.collection("minutes").where("ts", ">=", until - timedelta(hours=24))
                .where("ts", "<", until).order_by("ts").stream())
        prev_ts = None
        for d in docs:
            m = d.to_dict()
            if m.get("rate_mean_uSvh") is None:
                continue
            dt = (m["ts"] - prev_ts).total_seconds() if prev_ts else 60.0
            state, _ = anomaly.step(state, {"mean": m["rate_mean_uSvh"], "min": m.get("rate_min_uSvh", m["rate_mean_uSvh"]),
                                            "max": m.get("rate_max_uSvh", m["rate_mean_uSvh"]), "increment": None,
                                            "dt_s": dt, "reset": False, "expected_increment": None})
            prev_ts = m["ts"]
        if state:
            state["active"] = []
            log.info("anomaly baseline seeded: %.4f uSv/h over %.0f min", state["base_mean"], state["base_min"])
    except Exception as e:   # never block ingest on seeding
        log.error("anomaly seed failed: %s", e)
    return state


@app.get("/health")   # note: Cloud Run's front end reserves /healthz, so it never reaches the app
def health():
    return jsonify(ok=True)


@app.post("/v1/batch")
def batch():
    collector = authenticate()
    if not collector:
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    device = str(body.get("device_id", "")).strip()
    if not device or device not in ALLOWED.get(collector, set()):
        return jsonify(error="device not allowed for this collector"), 403
    raw = body.get("readings")
    if not isinstance(raw, list) or not raw or len(raw) > 3600:
        return jsonify(error="readings must be a non-empty list (max 3600)"), 400

    now = datetime.now(timezone.utc)
    rows = []
    for r in raw:
        try:
            rows.append({
                "ts": to_dt(r.get("ts", r.get("timestamp"))),
                "dose_rate_uSvh": float(r["dose_rate_uSvh"]),
                "dose_uSv": float(r["dose_uSv"]),
                "dose_time_s": int(r.get("dose_time_s", 0)),
                "dr_statistics_pct": int(r.get("dr_statistics_pct", 0)),
                "battery_pct": int(r.get("battery_pct", 0)),
                "flags": int(r.get("flags", 0)),
            })
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not rows:
        return jsonify(error="no valid readings"), 400
    rows.sort(key=lambda x: x["ts"])
    first, last = rows[0], rows[-1]

    # Bridge stamps received_at with its own (NTP) clock; a big gap means the collector clock is off.
    try:
        received_at = to_dt(body["received_at"]) if body.get("received_at") else now
    except (TypeError, ValueError):
        received_at = now
    clock_suspect = abs((received_at - last["ts"]).total_seconds()) > MAX_SKEW_S

    dev_ref = fs.collection("devices").document(device)
    prev = dev_ref.get().to_dict() or {}
    prev_dose, prev_ts = prev.get("last_dose_uSv"), prev.get("last_reading_ts")
    if prev_dose is not None and prev_ts is not None and prev_ts < first["ts"] and last["dose_uSv"] >= prev_dose:
        increment = last["dose_uSv"] - prev_dose          # covers gaps between batches
    else:
        increment = max(0.0, last["dose_uSv"] - first["dose_uSv"])  # first batch / reset / replay
    counter_reset = (prev_dose is not None and prev_ts is not None and prev_ts < first["ts"]
                     and last["dose_uSv"] < prev_dose)
    span_s = (last["ts"] - prev_ts).total_seconds() if prev_ts is not None and prev_ts < first["ts"] \
        else max((last["ts"] - first["ts"]).total_seconds() + 1, 1.0)
    rates = [r["dose_rate_uSvh"] for r in rows]
    summary = {
        "rate_min_uSvh": min(rates), "rate_mean_uSvh": sum(rates) / len(rates), "rate_max_uSvh": max(rates),
        "dose_increment_uSv": increment, "n_readings": len(rows),
    }

    msg = {"batch_ts": us(last["ts"]), "received_ts": us(now), "device_id": device, "source": collector,
           "readings": [{**r, "ts": us(r["ts"])} for r in rows], **summary}
    publisher.publish(TOPIC_R, json.dumps(msg).encode()).result(timeout=30)

    dev_ref.collection("minutes").document(last["ts"].strftime("%Y%m%d%H%M")).set({
        **summary, "ts": last["ts"], "dose_total_uSv": last["dose_uSv"],
        "battery_pct": last["battery_pct"], "dr_statistics_pct": last["dr_statistics_pct"],
        "clock_suspect": clock_suspect, "expire_at": last["ts"] + timedelta(days=MINUTE_TTL_DAYS),
    })

    is_newest = prev_ts is None or last["ts"] >= prev_ts   # replayed old batches don't overwrite live state
    alarm_state = prev.get("alarm_state", "normal")
    alarm_id = None
    th_r = thresholds_for(device)
    r_warn = float(th_r["rate_uSvh_warn"]) if th_r.get("rate_uSvh_warn") is not None else None
    r_high = float(th_r["rate_uSvh_max"]) if th_r.get("rate_uSvh_max") is not None else None
    rate_update = {}
    if is_newest and (r_warn is not None or r_high is not None):
        new_state = rate_level(summary["rate_max_uSvh"], alarm_state, r_warn, r_high)
        if new_state != alarm_state:
            worse = _RATE_ORDER[new_state] > _RATE_ORDER.get(alarm_state, 0)
            thr = (r_high if new_state == "rate_high" else r_warn) if worse else \
                  (r_high if alarm_state == "rate_high" else r_warn)
            a_type = new_state if worse else "rate_cleared"
            details = (f"dose rate {summary['rate_max_uSvh']:.3f} uSv/h > {thr:g} uSv/h" if worse else
                       f"dose rate back to {summary['rate_max_uSvh']:.3f} uSv/h ({alarm_state} -> {new_state})")
            alarm_id = raise_alarm(device, collector, a_type, last["ts"], summary["rate_max_uSvh"], thr, details=details)
            alarm_state = new_state
            rate_update["alarm_state_ts"] = last["ts"]
    if is_newest:
        rate_update.update({"rate_warn_uSvh": r_warn, "rate_alarm_uSvh": r_high})

    # behavioural anomalies (2026-12-19) — see anomaly.py; one alarm per episode start/clear, one per one-off
    anomaly_update = {}
    if is_newest:
        a_state = prev.get("anomaly_state") or seed_anomaly_state(dev_ref, last["ts"])
        a_state, a_events = anomaly.step(a_state, {
            "mean": summary["rate_mean_uSvh"], "min": summary["rate_min_uSvh"], "max": summary["rate_max_uSvh"],
            "increment": increment, "dt_s": span_s, "reset": counter_reset,
            "expected_increment": summary["rate_mean_uSvh"] * span_s / 3600.0})
        for e in a_events:
            a_type = "anomaly_cleared" if e["kind"] == "clear" else f"anomaly_{e['anomaly']}"
            a_id = raise_alarm(device, collector, a_type, last["ts"], e["value"], e["threshold"], details=e["details"],
                               extra={"anomaly": e["anomaly"], "anomaly_kind": e["kind"]})
            alarm_id = alarm_id or a_id
        anomaly_update = {"anomaly_state": a_state, "anomalies_active": a_state.get("active", [])}
    batt_prev = prev.get("battery_state", "ok")
    batt_state, batt_update = batt_prev, {}
    if is_newest:
        th_all = thresholds_for(device)
        b_low = float(th_all.get("battery_low_pct", BATTERY_LOW_PCT))
        b_crit = float(th_all.get("battery_critical_pct", BATTERY_CRITICAL_PCT))
        batt_state = battery_state(last["battery_pct"], batt_prev, b_low, b_crit)
        if _BATT_ORDER[batt_state] > _BATT_ORDER.get(batt_prev, 0):
            thr = b_crit if batt_state == "critical" else b_low
            b_alarm = raise_alarm(device, collector, f"battery_{batt_state}", last["ts"], last["battery_pct"], thr,
                                  details=f"device battery {last['battery_pct']} % <= {thr:g} %")
            alarm_id = alarm_id or b_alarm
        batt_update = {"battery_state": batt_state, "battery_low_pct": b_low, "battery_critical_pct": b_crit}
        if batt_state != batt_prev or "battery_state" not in prev:
            batt_update["battery_state_ts"] = last["ts"]
    if is_newest:
        dev_ref.set({**batt_update, **rate_update, **anomaly_update,
            "last_seen": now, "last_reading_ts": last["ts"], "last_dose_uSv": last["dose_uSv"],
            "last_rate_uSvh": last["dose_rate_uSvh"], "rate_mean_1m_uSvh": summary["rate_mean_uSvh"],
            "battery_pct": last["battery_pct"], "dr_statistics_pct": last["dr_statistics_pct"],
            "collector": collector, "status": "online", "clock_suspect": clock_suspect, "alarm_state": alarm_state,
        }, merge=True)

    return jsonify(ok=True, device_id=device, n=len(rows), dose_increment_uSv=increment,
                   clock_suspect=clock_suspect, alarm_id=alarm_id, replayed=not is_newest)


@app.post("/v1/event")
def event():
    collector = authenticate()
    if not collector:
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    device = str(body.get("device_id", "")).strip()
    e_type = str(body.get("type", "")).strip()
    if not device or device not in ALLOWED.get(collector, set()):
        return jsonify(error="device not allowed for this collector"), 403
    if e_type not in ("collector_online", "collector_offline"):
        return jsonify(error="unknown event type"), 400
    try:
        ts = to_dt(body["ts"]) if body.get("ts") else datetime.now(timezone.utc)
    except (TypeError, ValueError):
        ts = datetime.now(timezone.utc)
    status = "online" if e_type == "collector_online" else "offline"
    fs.collection("devices").document(device).set({"status": status, "status_ts": ts, "collector": collector}, merge=True)
    alarm_id = raise_alarm(device, collector, e_type, ts, details=body.get("details")) if status == "offline" else None
    return jsonify(ok=True, status=status, alarm_id=alarm_id)
