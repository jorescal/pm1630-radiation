"""Behavioural anomaly detection for one PM1630 (added 2026-12-19, user-requested).

Pure functions, no I/O: `step(state, m)` takes the previous state (a dict kept on devices/{id} as
`anomaly_state`) and one batch summary `m`, and returns (new_state, events). pm1630-ingest turns each
event into an alarm (Firestore `alarms` + Pub/Sub) and stores the new state.

Checks (all on the device's own history; none of these are radiation-safety limits — those are the
WARNING / ALARM levels in config/thresholds):
  rate_above_normal  minute mean > baseline + K·σ for >= RATE_CONSEC consecutive batches
                     (K = 3: "three standard deviations above background", Health Physics Society guidance)
  drift              60-min mean differs from the baseline by > K·σ_drift for >= DRIFT_SUSTAIN_MIN minutes
                     (up or down: source moved closer / farther, shielding changed, detector problem)
  stuck_sensor       dose counter not moving AND dose rate identical for >= STUCK_MIN minutes
                     (data looks alive but the detector output is frozen)
  dose_reset         device cumulative dose went backwards (counter reset on the device) — one-off
  dose_jump          counter rose by more than the measured rate explains — one-off

Baseline = exponentially weighted mean/variance of the minute means with a 24 h time constant
(BASE_TAU_MIN), active after WARMUP_MIN minutes of history. Minutes flagged "rate above normal" are kept
out of the baseline so a rise cannot teach itself to be normal; drift is allowed to adapt (it clears
when the baseline catches up after ~a day). σ has a floor (SIGMA_FLOOR_FRAC of the baseline) because
the device's own averaging can make minute means almost constant, which would otherwise turn tiny
changes into alarms. Floors and durations are engineering choices for this POC, not cited values.
"""
import math
import os

K = float(os.environ.get("ANOMALY_K", "3"))
BASE_TAU_MIN = float(os.environ.get("ANOMALY_BASE_TAU_MIN", "1440"))
WARMUP_MIN = float(os.environ.get("ANOMALY_WARMUP_MIN", "360"))
SIGMA_FLOOR_FRAC = float(os.environ.get("ANOMALY_SIGMA_FLOOR_FRAC", "0.05"))
RATE_CONSEC = int(os.environ.get("ANOMALY_RATE_CONSEC", "2"))
DRIFT_TAU_MIN = float(os.environ.get("ANOMALY_DRIFT_TAU_MIN", "60"))
DRIFT_FLOOR_FRAC = float(os.environ.get("ANOMALY_DRIFT_FLOOR_FRAC", "0.03"))
DRIFT_SUSTAIN_MIN = float(os.environ.get("ANOMALY_DRIFT_SUSTAIN_MIN", "15"))
STUCK_MIN = float(os.environ.get("ANOMALY_STUCK_MIN", "30"))
JUMP_FACTOR = float(os.environ.get("ANOMALY_JUMP_FACTOR", "3"))
JUMP_MARGIN_USV = float(os.environ.get("ANOMALY_JUMP_MARGIN_USV", "0.005"))

EPISODIC = ("rate_above_normal", "drift", "stuck_sensor")


def _alpha(dt_min, tau):
    return 1.0 - math.exp(-max(dt_min, 0.0) / tau)


def step(state, m):
    """state: dict or None. m: {mean, min, max, increment, dt_s, reset (bool), expected_increment}.
    Returns (state, events); each event = dict(kind='start'|'clear'|'point', anomaly, value, threshold, details)."""
    s = dict(state or {})
    ev = []
    dt_min = max(min(m.get("dt_s", 60.0) / 60.0, 60.0), 1 / 60)   # gaps longer than 1 h count as 1 h
    x = float(m["mean"])
    active = set(s.get("active", []))

    base, var, n = s.get("base_mean"), s.get("base_var", 0.0), s.get("base_min", 0.0)
    warm = base is not None and n >= WARMUP_MIN
    sigma = max(math.sqrt(max(var, 0.0)), SIGMA_FLOOR_FRAC * abs(base)) if base is not None else None

    # --- rate above normal (minute mean vs baseline) --------------------------------------------
    is_high = warm and x > base + K * sigma
    s["hi_n"] = s.get("hi_n", 0) + 1 if is_high else 0
    s["lo_n"] = s.get("lo_n", 0) + 1 if not is_high else 0
    if warm and "rate_above_normal" not in active and s["hi_n"] >= RATE_CONSEC:
        active.add("rate_above_normal")
        ev.append(dict(kind="start", anomaly="rate_above_normal", value=x, threshold=base + K * sigma,
                       details=f"minute mean {x:.4f} uSv/h > normal {base:.4f} + {K:g} sigma ({base + K * sigma:.4f})"))
    elif "rate_above_normal" in active and s["lo_n"] >= RATE_CONSEC:
        active.discard("rate_above_normal")
        ev.append(dict(kind="clear", anomaly="rate_above_normal", value=x, threshold=(base + K * sigma) if warm else None,
                       details=f"minute mean back to {x:.4f} uSv/h"))

    # --- drift (60-min mean vs baseline) ----------------------------------------------------------
    short = s.get("short_mean")
    short = x if short is None else short + _alpha(dt_min, DRIFT_TAU_MIN) * (x - short)
    s["short_mean"] = short
    if warm:
        sig_d = max(math.sqrt(max(var, 0.0)) / math.sqrt(DRIFT_TAU_MIN), DRIFT_FLOOR_FRAC * abs(base))
        off = short - base
        out = abs(off) > K * sig_d
        s["drift_out_min"] = s.get("drift_out_min", 0.0) + dt_min if out else 0.0
        s["drift_in_min"] = s.get("drift_in_min", 0.0) + dt_min if not out else 0.0
        if "drift" not in active and s["drift_out_min"] >= DRIFT_SUSTAIN_MIN:
            active.add("drift")
            ev.append(dict(kind="start", anomaly="drift", value=short, threshold=base,
                           details=f"60-min mean {short:.4f} uSv/h {'above' if off > 0 else 'below'} normal {base:.4f} "
                                   f"by {abs(off) / base * 100:.1f} % for >= {DRIFT_SUSTAIN_MIN:g} min"))
        elif "drift" in active and s["drift_in_min"] >= DRIFT_SUSTAIN_MIN:
            active.discard("drift")
            ev.append(dict(kind="clear", anomaly="drift", value=short, threshold=base,
                           details=f"60-min mean back near normal ({short:.4f} vs {base:.4f} uSv/h)"))

    # --- stuck sensor -----------------------------------------------------------------------------
    frozen = (m.get("increment", 0.0) == 0.0 and m["min"] == m["max"] and s.get("last_mean") == x)
    s["stuck_min"] = s.get("stuck_min", 0.0) + dt_min if frozen else 0.0
    if "stuck_sensor" not in active and s["stuck_min"] >= STUCK_MIN:
        active.add("stuck_sensor")
        ev.append(dict(kind="start", anomaly="stuck_sensor", value=x, threshold=STUCK_MIN,
                       details=f"dose rate fixed at {x:.4f} uSv/h and dose counter not moving for {s['stuck_min']:.0f} min"))
    elif "stuck_sensor" in active and not frozen:
        active.discard("stuck_sensor")
        ev.append(dict(kind="clear", anomaly="stuck_sensor", value=x, threshold=STUCK_MIN,
                       details="dose rate / dose counter moving again"))
    s["last_mean"] = x

    # --- dose counter reset / jump (one-off) ------------------------------------------------------
    if m.get("reset"):
        ev.append(dict(kind="point", anomaly="dose_reset", value=m.get("increment"), threshold=None,
                       details="device cumulative dose went backwards (counter reset on the device)"))
    else:
        exp_inc = m.get("expected_increment")
        inc = m.get("increment", 0.0)
        if exp_inc is not None and inc > JUMP_FACTOR * exp_inc + JUMP_MARGIN_USV:
            ev.append(dict(kind="point", anomaly="dose_jump", value=inc, threshold=JUMP_FACTOR * exp_inc + JUMP_MARGIN_USV,
                           details=f"dose counter +{inc:.4f} uSv, rate explains ~{exp_inc:.4f} uSv"))

    # --- baseline update (rate-above-normal minutes excluded) -------------------------------------
    if not is_high:
        if base is None:
            base, var = x, 0.0
        else:
            a = _alpha(dt_min, BASE_TAU_MIN)
            d = x - base
            base = base + a * d
            var = (1 - a) * (var + a * d * d)
        n += dt_min
    s.update(base_mean=base, base_var=var, base_min=n, active=sorted(active))
    return s, ev
