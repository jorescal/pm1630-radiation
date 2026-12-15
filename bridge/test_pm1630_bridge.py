import json, os, sys, tempfile
# Offline/online de-duplication test (open item 32). Run: python3 bridge/test_pm1630_bridge.py (needs paho-mqtt, requests).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pm1630_bridge as b

class Clock:
    t = 1000.0
    def __call__(self): return self.t
class Msg:
    def __init__(s, topic, payload, retain=False): s.topic, s.payload, s.retain = topic, payload.encode(), retain

def events(q):
    return [json.loads(r[0])["type"] for r in q.db.execute("SELECT body FROM q WHERE kind='event' ORDER BY id")]

def run(steps, db=None):
    db = db or tempfile.mktemp()
    q = b.Queue(db); c = Clock(); br = b.Bridge(q, session=object(), clock=c); n = [0]
    def reading():
        n[0] += 1; br.on_message(None, None, Msg(b.TOPIC_DATA, json.dumps({"ts": f"2026-12-14T00:{n[0]:06d}", "dose_rate_uSvh": .1, "dose_uSv": 1})))
    for kind, arg in steps:
        if kind == "data":       # arg seconds of 1 Hz data
            for _ in range(arg): reading(); c.t += 1; br.tick()
        elif kind == "quiet":
            for _ in range(arg): c.t += 1; br.tick()
        else: br.on_message(None, None, Msg(b.TOPIC_STATUS, kind, retain=arg))
    return events(q), db

# 1 collector restart blip: offline, back online + data in 5 s -> nothing
e,_ = run([("data",60),("offline",False),("quiet",3),("online",False),("data",60)]); print("blip", e); assert e == []
# 2 real outage (4 min stop): LWT offline -> 1 offline after 30 s, stall does not add, 1 online when data resumes
e,_ = run([("data",60),("offline",False),("quiet",240),("online",False),("quiet",2),("data",10)]); print("outage", e); assert e == ["collector_offline","collector_online"]
# 3 silent stall (no LWT): offline after 180 s, online on data
e,_ = run([("data",60),("quiet",200),("data",5)]); print("stall", e); assert e == ["collector_offline","collector_online"]
# 4 Dec-2026 BLE loop: LWT flaps online/offline every ~25 s, no data -> exactly one offline, no online
loop = [("data",30)] + [("offline",False),("quiet",15),("online",False),("quiet",10)]*30
e,_ = run(loop); print("ble loop", e); assert e == ["collector_offline"]
# 5 bridge restart during the outage: no repeat offline; online once data flows
e,db = run([("data",30),("quiet",200)])
e2,_ = run([("offline",True),("quiet",300)], db); print("restart during outage", e2); assert e2 == ["collector_offline"]  # same queue table, still the one event
e3,_ = run([("online",True),("data",5)], db); print("recovery after restart", e3); assert e3 == ["collector_offline","collector_online"]
# 6 bridge start with collector already up (retained online) -> nothing
e,_ = run([("online",True),("data",120)]); print("fresh start", e); assert e == []
print("ALL OK")
