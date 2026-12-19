# Offline tests for ingest/anomaly.py. Run: python3 ingest/test_anomaly.py
import os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anomaly as A

random.seed(1)
def minute(rate, inc=None, frozen=False, reset=False, noise=0.02):
    r = rate if frozen else rate * (1 + random.gauss(0, noise))
    lo, hi = (r, r) if frozen else (r * 0.97, r * 1.03)
    inc = (0.0 if frozen else r / 60) if inc is None else inc
    return dict(mean=r, min=lo, max=hi, increment=inc, dt_s=60, reset=reset, expected_increment=r / 60)

def run(seq, s=None):
    evs = []
    for i, m in enumerate(seq):
        s, ev = A.step(s, m)
        evs += [(i, e["kind"], e["anomaly"]) for e in ev]
    return s, evs

bg = [minute(0.13) for _ in range(24 * 60)]
s, ev = run(bg); print("24 h background:", ev); assert ev == [], ev
s0 = s

_, ev = run([minute(0.13) for _ in range(5)] + [minute(0.25) for _ in range(3)] + [minute(0.13) for _ in range(10)], s0)
print("3-min spike 0.25:", ev); assert [e[1:] for e in ev] == [("start", "rate_above_normal"), ("clear", "rate_above_normal")]

_, ev = run([minute(0.13) for _ in range(5)] + [minute(0.25)] + [minute(0.13) for _ in range(5)], s0)
print("1-min blip:", ev); assert ev == []

_, ev = run([minute(0.13 * (1 + 0.15 * min(i, 60) / 60), noise=0.01) for i in range(180)] + [minute(0.13, noise=0.01) for _ in range(240)], s0)
print("slow +15 % rise then back:", ev)
assert ("start", "drift") in [e[1:] for e in ev] and ("clear", "drift") in [e[1:] for e in ev]
assert "rate_above_normal" not in [e[2] for e in ev]

_, ev = run([minute(0.13, frozen=True) for _ in range(40)] + [minute(0.13)], s0)
print("stuck 40 min:", ev); assert [e[1:] for e in ev] == [("start", "stuck_sensor"), ("clear", "stuck_sensor")] and ev[0][0] == 30

_, ev = run([minute(0.13), minute(0.13, inc=0.0, reset=True), minute(0.13, inc=0.05), minute(0.13)], s0)
print("reset + jump:", ev); assert [e[1:] for e in ev] == [("point", "dose_reset"), ("point", "dose_jump")]

_, ev = run([minute(0.25) for _ in range(100)])
print("no baseline yet (warm-up):", [e for e in ev if e[2] != "drift"]); assert all(e[2] not in ("rate_above_normal", "drift") for e in ev)

print("ALL OK")
