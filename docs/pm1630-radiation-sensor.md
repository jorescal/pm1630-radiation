> Last updated: 2026-12-14
> Split out of ONC HQ Lab (homelab project) on 2026-08-15 — see that project's `mqtt-vm-operational.md`, `ip-vlan-plan.md`, and `homelab_build_plan_v5.md` for the interface-only pointer left behind there, and this project's own instructions doc for scope/roadmap/working style.

# PM1630 Radiation Sensor — Protocol, Pipeline & Verification

> Status: ✅ Decode protocol reverse-engineered and verified. ✅ MQTT publish pipeline built and verified end-to-end (2026-08-15), currently sinking into the ONC HQ Lab homelab's mqtt broker as a test environment. ✅ Pi collector (`pi-pm1630`) live since 2026-09-03, verified and hardened 2026-09-26 (stall watchdog, retained telemetry, LWT). ✅ PRTG collector-side requirements (retain/LWT/persistent connection) met 2026-09-26; the lab's PRTG now receives the collector's push heartbeat (2026-12-11). 🔄 Mobile app redesigned 2026-09-26 as a real-time personal exposure monitor with a global GPS exposure map (iOS + Android, phone as collector, local alarms + supervisor/RSO escalation, GCP backend) — see Mobile App section; not yet built. 🆕 Meraki integration architecture (MR33/MR18 capabilities, MQTT streaming vs Scanning API vs Dashboard API, automation endpoint map, verification plan) designed 2026-09-26 — see "Meraki Integration Architecture" section; not yet built or verified.
>
> ✅ **2026-12-19:** behavioural anomaly alerts live (rate above normal, drift, frozen sensor, dose counter reset/jump — vs the sensor's own 24 h baseline) + public anomaly line, shaded 24 h spans, in-range WARNING/ALARM chart lines.
>
> ✅ **2026-12-18/19:** dose-rate alarm levels live — WARNING > 0.4 µSv/h, ALARM > 20 µSv/h (project-owner choice for the POC, cited: HPS 3× background guidance, US NRC 10 CFR 20.1301(a)(2)); dashboard alarms + public-page red banner on ALARM.
>
> ✅ **2026-12-17:** item 33 closed — PRTG sensor "PM1630 data freshness (lab to GCP)" (#15305, Warning > 5 min / Down > 10 min on the public API `reading_age_s`) and a fallback resolver 1.1.1.1 on gcp-bridge CT 205; live collector-stop test of the bridge de-dup passed (one offline, one online).
>
> ✅ **2026-12-16:** battery alarm state live — ingest raises `battery_low` (≤ 20 %) / `battery_critical` (≤ 10 %), public page tile "Device battery" (state + %). Battery 77 % at deploy.
>
> ✅ **2026-12-14:** BigQuery gap of Dec 10/11 backfilled from the Firestore minute summaries (open item 27, 1420 rows, `source = 'backfill-firestore'`); dashboard alarm acknowledge deployed (item 31); bridge one-offline-per-outage logic with 30 s grace deployed on CT 205 (item 32); DC1 outage 20:57–23:22 found during the deploy — bridge buffered 141 batches, drained, nothing lost; µR display factor 100 adopted as the project convention (item 3, µR part). Battery 51 % on Dec 14 18:36 — ~0.5 %/h (item 29).
>
> ✅ **Current (2026-12-11): P0–P6 done.** Private dashboard (`https://pm1630-dashboard.web.app`, Google sign-in, read-only allow-list) and public page (`https://pm1630-public.web.app`, aggregated, cached 60 s) live; PRTG heartbeat live; "no data" alarm tested end to end. Next: open items 29–32 (battery drain, ±1 % uncertainty, alarm acknowledge, duplicate offline/online events). Mobile app (P7) not started.
>
> ✅ 2026-12-10/11: **lab → GCP path live** — `gcp-bridge` CT built (hub), bridge deployed, batches reach Cloud Run every 60 s and BigQuery again after the Pub/Sub subscriptions were recreated (they had expired). Collector restart-loop incident found and fixed the same day — see Scripts → Incident 2026-12.
>
> ✅ 2026-09-26: `pi-pm1630` state verified directly on the Pi (unit file, script, journal, BlueZ). Collector hardened the same day after a 49-hour silent stall — see Scripts → Incident. Scripts, Data plane and Roadmap sections now reflect the Pi, not the retired Mac.

---

## Device

**Polimaster PM1630** — handheld radiation dosimeter, BLE-capable.

- Observed BLE advertised name: `PM1630 #{{PM1630_SERIAL}}`
- Standard BLE Device Information service present (`0000180a-0000-1000-8000-00805f9b34fb`) — manufacturer, model, serial, firmware/hardware revision all readable via standard characteristics.
- Custom Polimaster data service and characteristics use a distinctive convention: the 128-bit UUID bytes decode as readable ASCII text when interpreted as a string. This makes the GATT layout self-documenting once you know to look:

| UUID | Decodes as (ASCII) | Purpose |
|---|---|---|
| `23506f6c-696d-6173-7465-725f55554944` | `#Polimaster_UUID` | Data service |
| `23496e73-7472-756d-656e-745f73657474` | `#Instrument_sett` | Device settings characteristic |
| `23496e73-7472-756d-656e-745f64617461` | `#Instrument_data` | **Device status characteristic — the one this pipeline reads** |
| `23496e73-7472-756d-656e-745f73706563` | `#Instrument_spec` | Spectrum characteristic (not yet used) |
| `23496e73-7472-756d-656e-745f68697374` | `#Instrument_hist` | Device history characteristic (not yet used) |
| `00002902-0000-1000-8000-00805f9b34fb` | (standard) | Client Characteristic Configuration descriptor (enables notify) |

Source: `PolismartGattAttributes.java`, decompiled from the vendor's official Android app (see Protocol reverse-engineering below).

## Protocol reverse-engineering

**Initial approach (superseded):** correlating captured BLE `Instrument_data` notify payloads against photos/video of the device's own on-screen display, across three separate capture sessions. This proved inconclusive — captured sessions either showed a flat/unchanging on-screen value, or (in one case using the vendor's iOS "RadFlash" app as the reference) didn't time-overlap with the script's own BLE connection window, since only one BLE connection can hold the device at a time.

**Working approach:** the user proposed decompiling the vendor's official Android app (`Polismart_5.1.140_apkcombo.com.xapk`) instead of guessing from traffic. Steps used:

1. Downloaded `jadx` (v1.5.1) from its GitHub releases.
2. Unzipped the `.xapk` to find the base `.apk`.
3. Decompiled with `jadx` to readable Java source.
4. Grepped the decompiled source for UUID/protocol-related strings to locate the authoritative parsing logic.

This gave two key files:

**`PolismartGattAttributes.java`** — the GATT UUID table above.

**`PolismartProtocolPM1630.java`** — `readStatusPacket(ByteBuffer, DatablockDB)`, the authoritative parser for the `Instrument_data` payload:

```java
protected boolean readStatusPacket(ByteBuffer byteBuffer, DatablockDB datablockDB) {
    byte b = byteBuffer.get(3);
    float f = byteBuffer.getFloat(4);
    long j = byteBuffer.getInt(8) & 4294967295L;
    float f2 = byteBuffer.getFloat(12);
    byte b2 = byteBuffer.get(16);
    byte b3 = byteBuffer.get(17);
    datablockDB.setDose(f * this.mUnitFactor);
    datablockDB.setDoseTime(j);
    datablockDB.setDoseRate(f2 * this.mUnitFactor);
    datablockDB.setBatteryLevel(b3);
    datablockDB.setDRStatistics(b2);
    datablockDB.setFlags(b & 255);
    ...
}
```

**`BasePolismartProtocol.java`** confirmed two more essential details: the payload is wrapped `ByteBuffer.wrap(value).order(ByteOrder.LITTLE_ENDIAN)` before `readStatusPacket` runs, and `value[0]` is a CRC8 checksum, validated via `getCRC8(value, value.length) == value[0]` before the rest of the payload is trusted.

### Byte layout (`Instrument_data`, little-endian)

| Offset | Type | Field | Notes |
|---|---|---|---|
| 0 | uint8 | CRC8 checksum | Covers the rest of the payload; validate before trusting the decode |
| 3 | uint8 (bitfield) | `flags` | |
| 4 | float32 | `dose` | × `mUnitFactor` → µSv (empirically confirmed for this device's current unit setting) |
| 8 | uint32 | `doseTime` | Seconds |
| 12 | float32 | `doseRate` | × `mUnitFactor` → µSv/h (same caveat) |
| 16 | uint8 | `drStatistics` | Percent |
| 17 | uint8 | `batteryLevel` | Percent |

**Open question / known limitation:** the exact value and behavior of `mUnitFactor` across different device-configured unit settings (e.g. if switched to mR/h or another unit) hasn't been independently confirmed from source — it's been empirically validated only against this device's current configuration (µSv/µSv-h). If the on-device unit setting is ever changed, re-validate against the screen before trusting new decoded output.

### Cross-validation

Decoded output was checked against two independent ground truths, both matching within display-rounding tolerance:

1. **The device's own LCD screen** — 873 µSv total dose / 0.12 µSv/h dose rate, matching the script's `dose=873.91 µSv` / `doseRate=0.1279 µSv/h`.
2. **The vendor's iOS "RadFlash" app**, connected to the same device independently.

## Scripts

### `pm1630_mqtt_publish.py` — collector of record on `pi-pm1630` (verified on the Pi 2026-09-26)

| Item | Verified value |
|---|---|
| Host | `pi-pm1630` — Raspberry Pi Zero W, Raspbian (Debian 12 base), kernel 6.12 armv6l; DHCP `{{PI_PM1630_IP}}`; reachable as `pi-pm1630.local` (mDNS) and by IP — `pi-pm1630.lab.local` not confirmed |
| Login | `labadmin` |
| Script | `/home/labadmin/pm1630_mqtt_publish.py` (previous version kept as `pm1630_mqtt_publish.py.bak`) — project copy of the same file: `pm1630_mqtt_publish.py` |
| Runtime | system `python3` 3.11, `bleak` (BlueZ D-Bus backend) + `paho-mqtt` in `~/.local` |
| Unit | `/etc/systemd/system/pm1630-mqtt.service` — `User=labadmin`, `EnvironmentFile=/home/labadmin/homelab-secrets/pm1630-mqtt.env` (provides `PM1630_MQTT_PASSWORD`), `ExecStart=/usr/bin/python3 -u …`, `Restart=always`, `RestartSec=15`, enabled |
| PM1630 BLE address | `{{MAC_PM1630}}` — `Trusted: yes`, **`Paired: no`** (the handoff doc's "paired/trusted" is only half right) |
| Device notify cadence | **~1 notification per second** (measured from journal timestamps) |

Behaviour (2026-09-26 version): scans for a device named `PM1630`, connects by address, subscribes to `Instrument_data`, decodes (byte layout above; Sv × 1,000,000 → µSv), prints one line per notify to the journal and publishes JSON to `homelab/telemetry/pm1630/data` with **`retain=True`**. LWT `offline` on `homelab/status/pm1630`, `online` published after connect, `offline` published on every exit path. **Exits (for systemd restart) on BLE disconnect or after 30 s without a notification.**

Published JSON shape (2026-09-26 — `dose_uSv` now 6 decimals, was 3; values illustrative):
```json
{"flags": 0, "dose_uSv": 940.252095, "dose_time_s": 23230881, "dose_rate_uSvh": 0.1299, "dr_statistics_pct": 1, "battery_pct": 98, "timestamp": "2026-09-26T08:42:04.592000+00:00"}
```

#### Incident 2026-09-24 → 09-26: silent 49-hour stall (fixed 2026-09-26)

- **Symptom:** last reading Sep 24 00:18:45 CST; service still `active (running)` on Sep 26; `bluetoothctl` showed `Connected: no`. No error in the collector or `bluetooth` logs.
- **Cause:** the 2026-09-03 Pi port's read loop (`while True: await asyncio.sleep(1)`) never checked the BLE link. bleak raises nothing when a peripheral drops, so the process stayed alive with no data and `Restart=always` never fired. The MQTT session (and therefore the `online` status/LWT) most likely stayed up the whole time — a status-topic check alone would have reported healthy.
- **Fix:** `disconnected_callback` + 30 s no-data watchdog → process exits non-zero → systemd restarts.
- **Verified 2026-09-26** with a forced `bluetoothctl disconnect`: exit detected at 02:26:52 (2 s), restart +15 s, first reconnect attempt hit bleak's 30 s connect timeout (also seen on a manual restart at 01:38 — the PM1630 seems to need a short while after a disconnect before accepting a new connection), second retry connected at 02:29:01. **Worst observed gap: ~2 min**, versus 49 h before.
- Cause of the original drop on Sep 24 is unknown (device was in range at RSSI −27 dBm afterwards).

#### Health check 2026-10-07

- Collector `active`, BLE `Connected: yes`, ~1 reading/s; dose counter 940.25 → 979.39 µSv between 2026-09-26 02:42 and 2026-10-07 21:39 (≈ 0.138 µSv/h average, consistent with the ~0.127 µSv/h displayed rate — no counter reset or jump).
- Pi rebooted uncleanly three times (logged as Sep 28, Oct 5, Oct 7 — timestamps are the fake-hwclock restore time, not the real boot time) due to **site power outages** (confirmed by user); the service recovered on its own each time. `vcgencmd get_throttled` = `0x0`, no SD/ext4 errors in the kernel log. Pi is on a surge suppressor (not a UPS).
- **Journal is volatile** (journald reports no persistent journal despite `/var/log/journal` existing), so collector/BLE history is lost at each reboot. User chose not to investigate further.

#### Incident ≤2026-12-03 → 12-10: collector restart loop, PM1630 not found (fixed 2026-12-10)

- **Found** during a status check on 2026-12-10: the hub broker log showed `pi-pm1630-collector` connecting and disconnecting every ~35 s on every retained day (Dec 3–10, ~2,500 reconnects/day). The Pi journal confirmed the loop: `Scanning for a device matching 'PM1630'...` → 15 s later `Device not found - exiting for systemd restart.` → systemd restart 15 s later; restart counter 3,204 since the last boot (~31 h at ~35 s per cycle). BlueZ `Powered: yes`. Start date unknown (the broker log only goes back to Dec 3; the Pi journal is volatile).
- **Cause:** the Pi could not see the PM1630 over BLE at all (the script connects to MQTT first, then scans 15 s — hence the 17 s MQTT sessions). Pi, BlueZ and broker were healthy.
- **Fix:** the user power-cycled the devices; readings resumed at once (18:17:30 CR: ~0.14 µSv/h, battery 98 %, `flags=0x00`, cumulative 1,190.54 µSv).
- **Why nothing alerted:** PRTG's Ping on the Pi stayed Up; its `IoT push: pi-pm1630 heartbeat` sensor has no sender yet (Down by design); the GCP "no data" alarm did not exist because the bridge was not deployed. See open items 25–26.

#### Dose-counter resolution (observed 2026-09-26)

The device's cumulative dose is a float32 in Sv. At ~940 µSv one float32 step is ≈ 0.00006 µSv, while one second at background (~0.13 µSv/h) adds only ≈ 0.000036 µSv. The counter therefore stays flat for several seconds and then moves in lumps (e.g. identical `940.203201` for 6 s; later steps of +0.000407 / +0.000233 µSv per second). Averaged over 02:23:05 → 02:42:03 (1,138 s) the counter rose 0.048487 µSv ≈ 0.153 µSv/h, broadly consistent with the displayed ~0.13 µSv/h dose rate. Consequence for the app's dose-increment design: use counter deltas over longer windows (or when the rate is elevated) and dose rate × Δt for short intervals at background — see Mobile App → Dosimetry model. Step size grows as the lifetime counter grows.

### Mac-era scripts (retired 2026-08-22)

Originally in `~/Desktop/` on Jorge's Mac with a venv at `~/ble-test-venv/` (`bleak` CoreBluetooth backend + `paho-mqtt`): `pm1630_decoded.py` (read-only console decoder, no network — still a useful offline test tool), `pm1630_read.py`, `pm1630_notify.py`, and the original Mac `pm1630_mqtt_publish.py` (interactive `getpass`, no LWT/retain). Project copies of the first three are kept; the project's `pm1630_mqtt_publish.py` now holds the Pi version.

### `meraki_inventory.py` — read-only Meraki Dashboard API inventory (added 2026-09-26)

GET-only script supporting the Meraki Integration Architecture section below: lists each MR AP (model, MAC, firmware, lat/lng, floor plan, tags), network Bluetooth settings, configured MQTT brokers (no secrets printed), Location & Scanning settings, floor plans, and Bluetooth clients seen in the last 24 h filtered for `PM1630`. API key via `getpass`. Project path `claude/meraki_inventory.py`. Not yet run.

## Data plane — current (verified 2026-09-26)

`pi-pm1630` publishes to the **ONC HQ Lab homelab's** Mosquitto broker:

| Field | Value |
|---|---|
| Broker | `{{LAB_BROKER_IP}}:1883` (plaintext + password/ACL, homelab `mqtt` VM) — TLS/8883 planned (homelab-owned, needs the Pi's AD CS client cert) |
| MQTT user | `pm1630` (write-only ACL on `homelab/telemetry/pm1630/#` and `homelab/status/pm1630`) |
| Telemetry topic | `homelab/telemetry/pm1630/data` — retained, qos 0, ~1 msg/s |
| Status topic | `homelab/status/pm1630` — retained `online`/`offline`, qos 1, LWT |
| Client ID | `pi-pm1630-collector` |

This remains the lab/area-monitor data plane. The mobile app does **not** use it — the app sends to the GCP "Location and scanning" stack (see Mobile App section). The `pm1630` user can't subscribe; lab-side verification uses the homelab's `testuser` (see `pm1630-homelab-handoff.md` §4).

Historical: first verified end-to-end from the Mac on 2026-08-15 (console output and `mosquitto_sub` matched field-for-field).

## Roadmap (updated 2026-09-26)

- **Done:** Pi collector (`pi-pm1630`, fixed area-monitor mode) live since 2026-09-03; hardened 2026-09-26 (stall watchdog, retained telemetry, finer dose resolution).
- **Next (2026-10-08, prioritised by user):** real-time dashboard on GCP with private + public views — see "Real-Time Dashboard" section (phases P0–P6).
- **After the dashboard (lab):** MR33 beacon-advertising + scanning coexistence test and `meraki_inventory.py` run (Meraki §8) — the only Meraki item blocking app checkpoints.
- **Then (product):** mobile app (iOS + Android) as the collector for worn units — BLE collector + local alarms first, GCP ingest, Site A/B beacon checkpoints, global GPS exposure map last. See Mobile App section.
- **Lab-side, homelab-owned:** TLS/8883 for the Pi, fixed-IP reservation for `pi-pm1630`, PRTG monitoring (now unblocked on the collector side).
- Not yet scoped: whether the Pi/area-monitor path eventually also reports to the GCP stack instead of the homelab broker.

## PRTG Monitoring — Collector Requirements (30s Poll, Homelab Side)

*Added 2026-08-21.* The ONC HQ Lab homelab plans to monitor `homelab/telemetry/pm1630/data` via PRTG at a 30-second poll interval once its Phase 5 (PRTG) is built — see that project's `homelab_build_plan_v5.md`, sections 6.3b and 6.6, for the full homelab-side design (ACL, an example EXE/Script sensor with a reading-age/freshness channel). This is independent of whatever this project does with the same data — the homelab wants its own visibility into the collector's health as part of its general monitoring coverage, separate from anything this project builds for its own purposes.

To make that possible, `pm1630_mqtt_publish.py` needs three changes on this side:

1. **Publish with the MQTT `retain` flag set.** PRTG's poll pattern is a short-lived `mosquitto_sub -C 1` snapshot read each cycle, not a persistent live subscriber — without `retain`, a poll landing between publishes gets nothing. In `paho-mqtt`: `client.publish(topic, payload, qos=..., retain=True)`.
2. **Set an LWT (Last Will and Testament) on `homelab/status/pm1630`** (retained, `online`/`offline` payload), matching the homelab's `homelab/status/<device>` convention. Configure via `client.will_set("homelab/status/pm1630", payload="offline", retain=True)` before `connect()`, then publish `"online"` (retained) right after a successful connect. This is what lets a PRTG freshness-check sensor tell "collector process is down" apart from "reading just hasn't refreshed yet" — retained telemetry data alone can't distinguish those two states.
3. **Run as a persistent, long-lived connection**, not a fresh BLE connect-and-disconnect per poll cycle. The PM1630 only accepts one BLE connection at a time (confirmed this session — the iPhone RadFlash app's connection dropped the Mac script's mid-session). Reconnecting BLE every 30s would be slower and risks that same connection-exclusivity conflict if anything else tries to read the device concurrently. Structure the collector as a long-running process (`launchd` on the Mac for now, `systemd` once this moves to a Pi) that holds the BLE connection open and publishes on the device's own notify cadence — PRTG's 30s figure is its own poll cadence, not a requirement on how often the device reports.

No broker/ACL change is needed on the homelab side for this — the `pm1630` mosquitto user's existing write-only grant (`homelab/telemetry/pm1630/#`) already covers the new `homelab/status/pm1630` LWT topic, since it's a wildcard.

**Status 2026-09-26: all three met** on `pi-pm1630` — LWT/`online` since the 2026-09-03 port, `retain=True` and the stall watchdog added 2026-09-26 (see Scripts). Caveat learned from the Sep 24 incident: the status topic reflects the MQTT session, not BLE data flow — a PRTG sensor should check **reading age on the retained telemetry** as well as the status topic. (The watchdog now makes a BLE stall end the process, which flips status to `offline`, but reading age remains the more direct check.)

## Real-Time Dashboard — GCP backend + private/public views

*Added 2026-10-08. Decisions stated/confirmed by the user 2026-10-08; design-level, nothing built. Prioritised **before** the Meraki tests and the mobile app.*

### Goal & decisions

- Real-time view of the sensor (**refresh ≤ 60 s**), and the first piece of the shared backend: the **server becomes the data source**, the phone app later becomes thin (collect, buffer, forward, local alarm). History, map, analytics and supervisor views come from the backend.
- **Platform: GCP** — reuse the "Location and scanning" project (user-reported 2026-10-08: project + billing, Firestore + Pub/Sub, Cloud Run in use, Firebase enabled — to verify with read-only `gcloud` before building).
- **Viewers:** the user privately now, plus a **public web page** (default Firebase `*.web.app` URL; custom domain later).
- **Meraki AP observations of the PM1630:** wanted, with an **easy off switch** — but **deferred** (user 2026-10-08: lab test for later); not in the first dashboard version.
- **Alarms in two places (user 2026-10-08):** on the phone (local, offline-safe) **and at the monitoring center** (dashboard + notifications). For the fixed Pi, which has no phone, the backend evaluates thresholds itself.
- **History is a core requirement (user 2026-10-08):** keep as much as possible at full resolution, at the lowest possible cost — see History & cost below.
- **Not hosted on the lab NGINX:** a public site there would open an inbound path into the lab (DC/AD CS live there), expose the home IP, and go down with every power outage. The lab only makes **outbound** HTTPS calls; the lab NGINX stays available for an internal/VPN-only mirror if ever wanted.
- **Local alarms stay on the phone** (offline/flight safety); the monitoring center gets the same alarm events from the backend.
- Honest limit: with today's fixed Pi collector the dashboard can't show a *person roaming* with continuous dose (BLE range ≈ one room). What it can show now is **which MR33 hears the PM1630** next to the dose stream — a first visual roaming test between the two Site A APs. Continuous roaming dose comes later from the phone collector, through the same backend.

### Architecture

```
pi-pm1630 ─MQTT─▶ homelab broker ◀─MQTT─ Aparta MR33 (homelab/telemetry/ble/meraki)
                        │  read-only MQTT user "gcp-bridge"
                  gcp-bridge (new Proxmox LXC, VLAN 30 — homelab provisions, this project owns the service)
                   ├─ every 60 s: one summary per device
                   ├─ alarm / offline events: immediately
                   └─ Meraki observations of the PM1630 MAC only — ON/OFF (bridge setting)
                        │ HTTPS POST, bearer device token (outbound only)
                        ▼
              Cloud Run "pm1630-ingest" ─▶ Firestore (live state, minute summaries, config)
                                        └▶ Pub/Sub ─▶ BigQuery subscription (full history, no code)
   Private dashboard (Firebase Hosting + Firebase Auth, user only): Firestore realtime, full detail
   Public page (Firebase Hosting, no login): Cloud Run "pm1630-public", response cached 60 s
```

- **Why a bridge, not a Pi change:** one service forwards both the dose stream and the Meraki feed; the Pi collector stays untouched; phones will later POST to the **same** ingest API.
- **Volume / cost:** ~2 Firestore writes per device per minute (live doc + minute summary) ≈ 2,900/day — well inside the free tier; raw per-second readings are not written to Firestore. Public viewers never read Firestore directly (cached endpoint), so traffic can't run up read costs.

### GCP project state (verified 2026-10-08, read-only `gcloud`)

- Project `{{GCP_PROJECT_ID}}` (account `{{OWNER_EMAIL}}`), shared with the existing "Location and scanning" (OSL) stack — **PM1630 resources must be additive and namespaced (`pm1630-…`) and must not modify OSL resources.**
- Enabled APIs: Cloud Run, Cloud Build, Artifact Registry, Firestore (+ `firebaserules`), Pub/Sub, BigQuery (+ Storage/Data Transfer), Secret Manager, IAM. **Not seen:** Firebase Hosting, Firebase Auth (Identity Toolkit), FCM — to confirm.
- Cloud Run (all `us-central1`): `meraki-to-pubsub`, `pubsub-to-firestore`, `osl-alert-sink`, `osl-daily-rollup`, `osl-deliver-webhook`, `osl-process-observations`, `osl-sweep-absences`, `osl-unknown-summary`.
- Firestore: `(default)` database, Native mode, `nam5` (US multi-region) — used by OSL.
- Pub/Sub topics: `scanning-api-post`, `presence-events` (OSL).
- BigQuery datasets: `location` (OSL).
- Planned PM1630 additions: Cloud Run `pm1630-ingest`, `pm1630-public` (`us-central1`); topics `pm1630-readings`, `pm1630-alarms`; BigQuery dataset `pm1630`; secret(s) `pm1630-device-token-*`; dedicated least-privilege service account `pm1630-ingest`.

### GCP resources — P1a foundations (✅ created and tested 2026-10-08)

- **Firestore:** named database **`pm1630`**, Native mode, `nam5` — user decision 2026-10-08 (own rules, zero risk to OSL's `(default)`; small cost because the free allowance only covers `(default)`).
- **Pub/Sub:** `pm1630-readings` (one message per 60 s batch), `pm1630-alarms`, `pm1630-deadletter` (+ hold subscription, 7-day retention).
- **BigQuery** dataset **`pm1630`** (location `US`, same as OSL's `location` dataset), no partition expiry (keep everything; untouched partitions drop to long-term pricing automatically):
  - `raw_batches` — one row per batch: `batch_ts`, `received_ts`, `device_id`, `source`, `readings` ARRAY<STRUCT<ts, dose_rate_uSvh, dose_uSv, dose_time_s, dr_statistics_pct, battery_pct, flags>>, minute summary columns; partitioned by `DATE(batch_ts)`, clustered by `device_id`. Nesting all ~60 readings in one row keeps Pub/Sub/BigQuery message counts at 1,440/day/device.
  - `alarms` — partitioned by `DATE(ts)`, clustered by `device_id`.
  - view `readings` — flat one-row-per-reading via `UNNEST`.
- **Pub/Sub → BigQuery subscriptions** (`--use-table-schema --drop-unknown-fields`, dead-letter after 5 attempts). Timestamps are sent as **integer microseconds since epoch** (the documented integer→TIMESTAMP mapping) to avoid string-format rejections. The Pub/Sub service agent gets `bigquery.dataEditor` on dataset `pm1630` only (BigQuery `GRANT … ON SCHEMA`).
- **Service account `pm1630-ingest`**: `pubsub.publisher` on the two PM1630 topics only; `datastore.user` with an IAM condition limiting it to database `pm1630`; `secretmanager.secretAccessor` on the PM1630 token secret only.
- **Device token** `pm1630-device-token-pi-pm1630` in Secret Manager — generated locally with `openssl`, piped straight in, never printed.
- **Firebase Hosting / Auth / FCM not enabled yet** — needed at P5 (dashboard) and for phones later.
- **Verified 2026-10-08 (run in Cloud Shell):** Firestore `pm1630` created (`freeTier: false`, delete protection on); topics, dataset, tables, view, BigQuery + dead-letter subscriptions, service account, conditional Firestore role, token secret all created. End-to-end test: a JSON batch with integer-microsecond timestamps and a nested `readings` array landed in `raw_batches` and the `readings` view within 60 s; dead-letter empty. A `test-device` row remains in history (delete later with DML once out of the streaming buffer).
- **⚠️ 2026-12-11: the three subscriptions had expired.** `pm1630-readings-to-bq`, `pm1630-alarms-to-bq` and `pm1630-deadletter-hold` were created 2026-10-08 with Pub/Sub's **default 31-day inactivity expiration**; with no traffic after the Oct 8 tests they were removed automatically (~Nov 8; audit log shows no DeleteSubscription call). The topics have no retention, so the first ~24 h of bridge batches (2026-12-10 19:06 → 2026-12-11 ~18:50 CR) were dropped before BigQuery; Firestore minute summaries for that window exist until their 30-day TTL. **Recreated 2026-12-11** from the Mac's `gcloud` with the same settings plus `--expiration-period=never` (`expirationPolicy {}`), and `roles/pubsub.subscriber` for the Pub/Sub service agent on both BigQuery subscriptions (dead-letter forwarding). Verified: new batches in `raw_batches` within 90 s. **Rule from now on: every `pm1630-*` subscription is created with `--expiration-period=never`.**
- Note: the project IAM policy is now **version 3** (conditional binding). Future unconditional `gcloud projects add-iam-policy-binding` calls may need `--condition=None`.

### P1b — `pm1630-ingest` Cloud Run service (✅ deployed and tested 2026-10-08)

Project copy: `pm1630-ingest/main.py`, `requirements.txt`, `Procfile` (Flask + gunicorn, buildpack source deploy).

- `POST /v1/batch` — bearer token → collector (`TOKEN_<COLLECTOR>` env from Secret Manager), device must be in `DEVICES_<COLLECTOR>` (`|`-separated). Accepts ISO or epoch s/ms/µs timestamps; publishes the batch (µs timestamps) to `pm1630-readings`; writes `devices/{id}/minutes/{yyyyMMddHHmm}` (with `expire_at` for a 30-day TTL) and the live `devices/{id}` doc. Dose increment = counter delta vs the previous batch's last value (covers gaps), else within-batch delta. Replayed older batches never overwrite live state. `clock_suspect` when the bridge's `received_at` and the last reading differ by > 5 min.
- Thresholds from Firestore `config/thresholds` (`default` / `devices.<id>`, key `rate_uSvh_max`); **none configured = no radiation alarms** (values must come from an RSO / cited source). Entering/leaving `rate_high` writes `alarms/{id}` and publishes to `pm1630-alarms`.
- `POST /v1/event` — `collector_online` / `collector_offline`; offline raises an alarm.
- `GET /health` (renamed from `/healthz` 2026-10-08: Cloud Run's Google front end intercepts `/healthz` and returns its own 404).
- Tested locally against stubbed Pub/Sub/Firestore: 401 on bad token, 403 on foreign device, batch summary/increment, threshold alarm + no repeat, replay handling, offline alarm.
- **Verified 2026-10-08:** URL `{{PM1630_INGEST_URL}}` (equivalent newer form `{{PM1630_INGEST_URL_ALT}}`); revision `00002` serves `/health` → `{"ok":true}`; Firestore TTL on `minutes.expire_at` **ACTIVE**; bad token → 401; good batch → 200 (`dose_increment_uSv` 0.0 for a single-reading first batch, as designed); row landed in BigQuery `raw_batches` with `source = pi-pm1630`; Firestore `devices/test-device` live doc shows `status: online`, `collector: pi-pm1630`, `last_dose_uSv: 979.4`.
- Deploy: public at the IAM level (`--allow-unauthenticated`) because the bridge has no Google identity; auth is enforced by the bearer token. Max 2 instances, scale to zero.

### Bridge container `gcp-bridge` — ✅ built 2026-12-10 (hub: CT on the lab Proxmox, VLAN 30, `{{GCP_BRIDGE_IP}}`; plan of 2026-10-08 below)

| Item | Plan | To reconcile with lab docs |
|---|---|---|
| Host | Proxmox **unprivileged LXC**, Debian 12, 1 vCPU / 512 MB / 4 GB, onboot, included in existing backup job | which node/storage; backup policy |
| Network | VLAN 30 (same as broker and Pi), static IP + DNS name `gcp-bridge.lab.local` | free IP in `ip-vlan-plan.md` VLAN 30 table |
| Firewall | inbound: SSH from admin VLAN only; outbound: TCP 1883 (later 8883) to `{{LAB_BROKER_IP}}`, HTTPS 443 to `*.run.app` / Google APIs, NTP | existing firewall policy for VLAN 30 |
| Broker access | read-only Mosquitto user `gcp-bridge` (see open item 24); move to 8883/mTLS with an AD CS client cert when the Pi does | `mqtt-vm-operational.md` ACL conventions |
| Software | `/opt/pm1630-bridge` Python venv (`paho-mqtt`, `requests`), systemd `pm1630-bridge.service`, `Restart=always`, secrets via `EnvironmentFile` (mode 600: MQTT password, device token) | — |
| Function | subscribe `homelab/telemetry/pm1630/data` + `homelab/status/pm1630`; every 60 s POST one batch (all readings + summary) to `pm1630-ingest`; offline/online events immediately; Meraki forwarding OFF by default (`FORWARD_MERAKI=false`, phase P7) | — |
| Resilience | SQLite queue `/var/lib/pm1630-bridge/queue.db` — buffer while the internet/GCP is unreachable, replay in order, capped (~7 days) | — |
| Time | LXC uses the Proxmox host clock (NTP). The Pi has no RTC — after a power outage its first readings can carry a stale clock until NTP syncs, so the bridge also stamps `received_ts` and ingest flags batches whose device clock is skewed > 5 min | — |
| Health | backend treats "no batch > 3 min" as `stale` → monitoring-center alarm; bridge logs one line per batch | — |
| Ownership | homelab provisions the LXC, IP, firewall and MQTT user; this project owns everything inside `/opt/pm1630-bridge` and the unit | — |

### P3 — bridge service (✅ deployed 2026-12-10)

- **Deployed 2026-12-10** on `gcp-bridge`: code fetched from this repo at commit `1d93887` with SHA-256 checks, venv (paho-mqtt 2.2.0), unit enabled. `bridge.env` (root, 600): MQTT password generated inside the CT (the broker got only its hash), device token piped from Secret Manager → SSH → file; neither was displayed. `DEVICE_ID=pm1630-{{PM1630_SERIAL}}`, `INGEST_URL={{PM1630_INGEST_URL_ALT}}`.
- MQTT user `gcp-bridge` verified from the CT: connect Success, telemetry + retained `online` received, publish refused (`Not authorized`).
- First batch 2026-12-10 19:07:57 CR: `batch sent n=59 inc=0.001979 uSv queue=0`; one batch per minute since.

- **Offline/online de-duplication (open item 32, code 2026-12-14, `374446c`):** one `collector_offline` per outage — whichever comes first of (a) the LWT status topic saying `offline` for `OFFLINE_GRACE_S` = 30 s, (b) no readings for `STALE_SECONDS` = 180 s (also counted from bridge start) — and one `collector_online` only when readings flow again; an LWT `online` without data is not treated as recovery (in the Dec 2026 BLE loop the collector reconnected every ~30 s with no data, which now gives exactly one offline and no false recoveries). A collector/systemd restart of a few seconds raises nothing. The state last reported to the backend (`reported`, `offline_since`) is kept in a `kv` table of the SQLite queue DB, so bridge restarts neither repeat an offline nor invent an online. `bridge/test_pm1630_bridge.py`: 6 scenarios with a fake clock (restart blip, 4-min outage, silent stall, BLE loop, bridge restart during an outage, fresh start) — all pass. Update procedure: `tools/bridge_deploy.sh <commit> [local-file]` (pinned commit, backup of the old script, restart, journal). **Deployed 2026-12-14 23:17:56 CR** on CT 205 from the proxmox-a node shell: the CT could not resolve GitHub (DC1 down, see below), so the file was fetched on the host and copied in with `pct push`; SHA-256 `35c6e06ed0f8c7a9…` = commit `374446c` (old script `43b9930e…` kept as `pm1630_bridge.py.bak-20261214-*`); journal `bridge up … grace=30s stale=180s`, MQTT connected. After DNS returned, the 141 queued batches drained in ~30 s (queue 0 at 23:25:50), no dead-lettered items, no offline/online events (collector stayed online — correct). **Live outage test passed 2026-12-17:** collector stopped on the Pi 00:59:45–01:03:45 CR (`systemctl stop/start pm1630-mqtt`); bridge journal: 00:59:45 LWT offline ("alarm after 30 s unless it recovers"), 01:00:15 one `collector_offline` reported and sent (the 180 s stall rule added nothing), 01:03:50 one `collector_online` "data resumed".
- **Incident 2026-12-14 20:57 → 23:22 CR — DC1 down, bridge could not resolve Cloud Run:** DC1 (VM 100, lab AD + DNS, hub-owned) stopped by itself at 20:57:17 (no Proxmox stop/shutdown task). **Cause (found by the hub 2026-12-16):** the Windows Server evaluation licence on dc1 and adcs had expired, so Windows shut itself down every hour (`wlms.exe`); both were rearmed and activated (licensed to ~2027-06-14) and PRTG now watches licence expiry — hub doc `docs/vms/windows-licensing.md`. CT 205 resolves through DC1 only, so every send failed with a name-resolution error and batches queued (134 by 23:17). Started with `qm start 100` at 23:22:54 (user-approved); DNS answered ~2 min later and the queue drained. Nothing lost; nothing alerted on the GCP side because readings kept flowing into the bridge — the lab → GCP leg has no freshness alarm of its own (hub's planned PRTG bridge freshness check would have caught it).

Original design notes (2026-10-08):

Project copy: `pm1630-bridge/pm1630_bridge.py`, `requirements.txt`, `pm1630-bridge.service`.

- Subscribes to `homelab/telemetry/pm1630/data` (QoS 0) and `homelab/status/pm1630` (QoS 1) as the read-only `gcp-bridge` user.
- **Skips retained telemetry** (the Pi now publishes with `retain=True`, so a reconnect would otherwise re-send an old reading) and de-duplicates by timestamp.
- Every 60 s queues one batch `{device_id: pm1630-{{PM1630_SERIAL}}, received_at, readings[]}`; LWT status changes and a **"no readings > 180 s" stall** queue `collector_offline`/`collector_online` events (startup with retained `online` sends nothing).
- Local **SQLite queue** (`/var/lib/pm1630-bridge/queue.db`, cap ~7 days) — sends oldest-first, exponential back-off to 5 min on network/5xx errors, 400/401/403/413 moved to a `dead` table instead of blocking the queue; partial window kept on shutdown.
- `FORWARD_MERAKI` reserved (P7), ignored with a warning if set.
- systemd unit: dedicated `pm1630bridge` user, `EnvironmentFile=/etc/pm1630-bridge/bridge.env` (MQTT password + device token, mode 600), `Restart=always`, hardening (`ProtectSystem=strict`, `ProtectHome`, `NoNewPrivileges`, `PrivateTmp`).
- Tested locally with mocked MQTT messages and HTTP: retained/duplicate/bad messages skipped, batch flush, outage → back-off → replay, LWT offline event, stall detection and resume, 403 → dead table without blocking later items.

### History & cost (added 2026-10-08)

- **Keep every reading** (~1/s per device), not just minute summaries: the bridge sends one HTTPS batch per 60 s containing all raw readings plus the summary; ingest publishes the raw batch to Pub/Sub → **BigQuery raw table** (partitioned by day, clustered by device) and writes only live state + minute summary to Firestore.
- **Order of magnitude per device:** ~86,400 readings/day ≈ 10–15 MB/day uncompressed ≈ 4–5 GB/year. At list prices (to re-check at build time) that sits inside BigQuery's free storage/query allowance for a handful of devices, then costs cents per month; BigQuery moves untouched partitions to cheaper long-term storage automatically. Pub/Sub and Cloud Run volumes (1,440 batches/day) are far below their free allowances.
- **Cost guards:** no per-reading Firestore writes; dashboards query BigQuery only through pre-aggregated tables/views (1-min, 1-h) instead of scanning raw data; budget alert on the GCP project.
- **Gaps:** if the bridge loses internet it buffers locally (SQLite) and replays; if the lab is down entirely, rate history for that window is lost but the device's cumulative dose counter still covers the total. Future option: backfill from the PM1630's own on-board history (`#Instrument_hist` characteristic — not yet decoded).
- Optional second copy: a full-resolution local archive in the homelab (free disk), if the lab resources allow — pending review of ONC HQ Lab resources.

### Monitoring-center alarms (added 2026-10-08)

- Ingest evaluates per-organisation thresholds (dose rate, cumulative per shift/day) on every batch and writes an `alarms/{id}` document (device, type, value, threshold, time, acknowledged-by).
- Dashboard: realtime alarm banner/sound, acknowledge button (✅ 2026-12-14, see P5), alarm history (BigQuery).
- Notifications via n8n (channel TBD). Collector `offline`/stale (no data > N min) is also an alarm type, so a silent stall like Sep 24 reaches the monitoring center.
- Phone-raised alarms (later) arrive through the same API with their original timestamp.
- **Delivery model (user 2026-10-08): independent subscribers.** The alarm lives in the database; every client — monitoring-center dashboard, each phone — receives it from there on its own (Firestore realtime listener while open; push notification, e.g. Firebase Cloud Messaging, when the app is in the background), wherever it is. No client depends on another to relay it.

### Data model (proposed)

| Firestore path | Content |
|---|---|
| `devices/{deviceId}` | live: last summary, `last_seen`, collector `status` (online/offline/stale), battery, uncertainty |
| `devices/{deviceId}/minutes/{yyyyMMddHHmm}` | 60 s summary: `rate_min/mean/max_uSvh`, `dose_increment_uSv`, `dose_total_uSv`, `n_readings`, `dr_statistics_pct`, `battery_pct` (TTL ~30 days; long-term history in BigQuery) |
| `devices/{deviceId}/meraki/latest` | per-AP RSSI / last-seen for the device (written only when Meraki forwarding is on) |
| `config/public` | `public_enabled`, `show_meraki` (both read by the API and the dashboards; off = not served, not just hidden) |

Dose increment per minute uses the device's cumulative counter delta (60 s windows are long enough at background — see Scripts → Dose-counter resolution).

### P5 — private dashboard (✅ live 2026-12-11)

- **Firebase added to `{{GCP_PROJECT_ID}}` on 2026-12-11** (user-approved; cannot be undone — Firebase services can be disabled, Firebase itself cannot be removed; deleting the Firebase project would delete the whole GCP project incl. OSL). Blaze plan (billing was already on), Google Analytics **off**. IAM is shared with the GCP project.
- **Auth:** Google provider only; support e-mail the owner; authorised domains: defaults + `pm1630-dashboard.web.app`. Signing in grants nothing by itself.
- **Hosting:** own site **`pm1630-dashboard`** (`https://pm1630-dashboard.web.app`), web app `pm1630-dashboard`; the project's default site is left unused (OSL's to decide). Code in `dashboard/` (static, no build step; Firebase config read from the reserved `/__/firebase/init.json`, nothing project-specific committed). Headers: no-cache, `X-Frame-Options: DENY`, `nosniff`, `no-referrer`.
- **Firestore rules for `pm1630`** (`dashboard/firestore.rules`, first deploy 2026-12-11 — replaced the creation-time rules): browsers may only **read** `devices`, `devices/*/minutes`, `alarms`, and only with a verified e-mail listed in `access/{email}`; `access/{email}` is created with an admin token from Cloud Shell (owner added 2026-12-11). Everything else denied; the Admin SDK in Cloud Run is unaffected. **Verified 2026-12-11:** unauthenticated REST reads of `devices`, `alarms`, `config/thresholds`, `access` → `403 PERMISSION_DENIED`; signed in as the owner → live data.
- **Deploy:** from Cloud Shell (`firebase-tools` 15.37.0, already authenticated): `firebase deploy --only hosting,firestore:rules --project {{GCP_PROJECT_ID}}` in `dashboard/` (see `dashboard/README.md`).
- **Verified live 2026-12-11 19:38 CR:** status Online (last batch 35–55 s), 0.129 µSv/h, cumulative 1,194.002 µSv (+3.46 µSv since Dec 10 18:17 ≈ 0.138 µSv/h, consistent with the hourly bars of ~0.13–0.15 µSv), 24 h history from the Firestore minutes (covers the BigQuery gap), two `collector_offline` alarms Dec 10 19:31/19:32 CR.
- **Acknowledge alarms (open item 31, ✅ deployed 2026-12-14):** chosen design — a narrowly scoped Firestore rule, no new Cloud Run endpoint. A listed viewer may `update` an alarm only while `acknowledged == false`, and only the three keys `acknowledged` (must become `true`), `acknowledged_by` (must equal the signed-in verified e-mail) and `acknowledged_at` (must equal `request.time`, i.e. `serverTimestamp()`); nothing else in the alarm can change, an acknowledgement cannot be undone or re-attributed, alarms cannot be created or deleted from a browser. Dashboard: "Acknowledge" button per unacknowledged alarm, red marker on unacknowledged rows, "N unacknowledged" count, acknowledger + time shown; the details column now shows the event reason. Deployed from Cloud Shell with `tools/dashboard_deploy.sh` (rules compiled and released; unauthenticated read and write both `403`). **Verified live 2026-12-14 23:09 CR** (signed in as the owner): acknowledging the Dec 10 19:31:55 offline alarm recorded the e-mail and server time; from the same signed-in page these were all refused with `permission-denied` — re-acknowledging, undoing an acknowledgement, acknowledging while changing `type`, acknowledging as another e-mail, acknowledging with a client timestamp, creating an alarm, deleting an alarm, writing `devices` — and the alarm used for the tests stayed unacknowledged. The list showed 12 offline alarms, several of them LWT blips (Dec 12–13) that item 32's grace period would not have raised. Any listed account can acknowledge — fine while the allow-list is the monitoring center; add a role check in `access/{email}` when RSO/operator roles exist.
- **Observations to follow up (not yet explained):** (a) battery 98 % (Dec 10 18:17) → 85 % (Dec 11 19:38) — ~13 points/day with a permanent BLE connection would empty it in about a week, which could also explain a future "device not found" loop (hypothesis, open item 29); (b) since the power-cycle the device reports ±1 % statistical uncertainty and a nearly flat minute band, versus ±25 % before — likely the device's own averaging after restart, not a pipeline change (to check against the LCD, open item 30); (c) the two Dec 10 offline alarms are unacknowledged and the dashboard has no acknowledge button yet (open item 31).

### P6 — public page (✅ live 2026-12-11)

- **URL:** `https://pm1630-public.web.app` (Firebase Hosting site `pm1630-public`, `public-page/`), no login. `/api/**` is rewritten to Cloud Run **`pm1630-public`** (`public-api/`, us-central1, `--allow-unauthenticated`, `--max-instances 1`, 256 MiB), service account **`pm1630-public`** with `roles/datastore.viewer` conditioned to database `pm1630` (`title=pm1630-db-only`). `DEVICE_ID` is a deploy-time env var, never returned.
- **Serves one aggregated document**, `Cache-Control: public, max-age=60, s-maxage=60`: status (online / stale > 180 s / offline), reading age, dose rate now (1-min mean), dose since local midnight (America/Costa_Rica) + minutes of data, 24 h of 15-min averages (mean, max, dose). In-memory cache of 25 h of minute summaries with incremental reads (~1,500 reads on a cold start, ~3 per refresh — local test). Off switch: `config/public {public_enabled, label}` (set `true`, label "PM1630 test unit", 2026-12-11).
- **Battery alarm state (✅ live 2026-12-16, user-requested — reverses the earlier "no battery on the public page" choice):** `pm1630-ingest` (revision `pm1630-ingest-00003-tcv`) evaluates the device battery on every newest batch: **LOW ≤ 20 %, CRITICAL ≤ 10 %** (user-chosen 2026-12-16; no Polimaster-documented PM1630 low-battery level was found; overridable per device in `config/thresholds` as `battery_low_pct` / `battery_critical_pct`). Worse states apply at once and raise one `battery_low` / `battery_critical` alarm (Firestore `alarms` + Pub/Sub, acknowledgeable in the private dashboard); recovery needs the threshold + 5 points (so 20/21 % jitter gives one alarm, OK again above 25 %) and raises no alarm; a missing/0 % reading keeps the last state. State stored on `devices/{id}` as `battery_state`, `battery_state_ts`, `battery_low_pct`, `battery_critical_pct`. `pm1630-public` (revision `pm1630-public-00003-mmn`) returns `battery {pct, state, low_pct, critical_pct}`; the page shows a "Device battery" tile (OK green / LOW amber / CRITICAL red · %, "last known value" when the feed is not online). Deployed with `tools/battery_alarm_deploy.sh`; verified live: `pct 77, state ok`, device id not in the response. State logic tested offline (jitter, crossings, recovery, missing values).
- **Radiation dose-rate levels (✅ live 2026-12-19 00:1x CR, user-requested 2026-12-18):** `config/thresholds.default` (Firestore `pm1630`) = `rate_uSvh_warn` **0.4**, `rate_uSvh_max` **20** µSv/h, plus `rate_source` / `rate_set_at` provenance. **Basis, recorded as the project owner's POC choice — not regulatory investigation levels:** WARNING ≈ 3× the ~0.13 µSv/h background, after the Health Physics Society "Ask the Experts" guidance that three times normal background is a reasonable routine-monitoring alarm point (hps.org q8910); ALARM = US NRC 10 CFR 20.1301(a)(2), dose in any unrestricted area ≤ 0.02 mSv in any one hour (= 20 µSv/h); for context the NRC "radiation area" starts at 0.05 mSv/h at 30 cm. A customer's RSO sets real values (and Costa Rica's own regulator applies, not the NRC). **Evaluation** (`pm1630-ingest` `00004-5gc`, `rate_level()`): each batch's **highest** 1 Hz reading (catches short X-ray exposures a 1-min mean would smooth); worse level at once → one `rate_warning` / `rate_high` alarm; clearing needs < 90 % of the level being left (`RATE_CLEAR_FRACTION`, so ALARM clears ≤ 18, WARNING ≤ 0.36 µSv/h) → one `rate_cleared` alarm with the transition in `details`; a level missing from the config is off. State on `devices/{id}`: `alarm_state` (`normal` / `rate_warning` / `rate_high`), `alarm_state_ts`, `rate_warn_uSvh`, `rate_alarm_uSvh`. Logic tested offline (edge jitter, rise, clear, no levels). **Public page:** `pm1630-public` `00004-9kg` returns `radiation {state, warn_uSvh, alarm_uSvh}`; the page shows a **red, pulsing full-width banner only while `rate_high`** ("RADIATION ALARM — dose rate above 20 µSv/h" / "2,000 µR/h", with the source and "follow your RSO's procedures"; "last known state" if the feed is not online; no animation with reduced motion). User chose the banner only (no tile, no chart lines). **Dashboard:** alarms appear in the list (acknowledgeable); the note under Alarms now states both levels and their basis. Deployed with `tools/rate_alarm_deploy.sh`; verified live: API `radiation {state normal, warn 0.4, alarm 20}` at 0.1298 µSv/h, banner hidden; banner checked by feeding the page a simulated `rate_high` in the browser only (text in µSv/h and µR/h, screenshot) — no real exposure test yet. Note: browsers may keep the old `app.js` up to ~1 h after a Hosting deploy.
- **"How close to the limits" card (✅ live 2026-12-19 ~02:45 CR, user-requested):** under the tiles; hidden if no levels are configured. A sentence in plain words ("Normal — 0.13 µSv/h is 3.1× below the WARNING level (0.4 µSv/h) and 154× below the ALARM level (20 µSv/h)"; above WARNING: how many times below ALARM; above ALARM: how many times the ALARM level) and a **logarithmic gauge 0.05–100 µSv/h** (each step 10×; ALARM is ~150× background, so a linear bar would hide the distance) with green / amber / red zones split at WARNING and ALARM, a "now" pointer (1-min mean) and a dashed tick for the **24 h peak** (highest `rate_max_uSvh` of the 15-min buckets). Follows the µSv ↔ µR switch; note under it repeats the POC basis of both levels. Page-only change (data already in the API: `rate_now_uSvh`, `radiation`, `series_15min`). Checked locally (light/dark, normal and warning mock data, no console errors) and live (Normal 0.13 µSv/h; µR view 13 / 40 / 2,000 µR/h).
- **Behavioural anomaly alerts (✅ live 2026-12-19 10:44 CR, user-requested; `ingest/anomaly.py`, tests `ingest/test_anomaly.py`):** compare the sensor with **its own** recent behaviour — not safety limits (those are WARNING / ALARM above). Baseline = exponentially weighted mean/variance of the minute means, 24 h time constant, kept on `devices/{id}.anomaly_state`; on first run it is **seeded from the last 24 h of Firestore minute summaries** (live: 0.1295 µSv/h over 1,439 min, no alarms raised while seeding). Checks: (1) **rate above normal** — minute mean > baseline + 3σ for ≥ 2 consecutive batches (3σ after the HPS "three standard deviations above background" guidance), such minutes kept out of the baseline; (2) **drift** — 60-min mean away from the baseline by > 3σ_drift (floor 3 % of baseline) for ≥ 15 min, up or down, baseline allowed to adapt; (3) **stuck sensor** — dose counter not moving and rate identical for ≥ 30 min; (4) **dose counter reset** (went backwards) and **jump** (> 3× what the rate explains + 0.005 µSv) — one-off. σ floor 5 % of baseline because the device's averaging can make minute means nearly constant; the floors and durations are engineering choices for the POC (env-overridable `ANOMALY_*`), not cited values. Alarms: `anomaly_rate_above_normal` / `anomaly_drift` / `anomaly_stuck_sensor` (start) + `anomaly_cleared` (with `anomaly`, `anomaly_kind`), `anomaly_dose_reset` / `anomaly_dose_jump` (point) — acknowledgeable in the dashboard. Offline tests: 24 h of noisy background → no alarm; 3-min spike, slow +15 % rise, 30-min freeze, reset, jump → one start/clear or point each; no alarm before a baseline exists. **Public:** API `anomaly {active, spans_24h, points_24h}` (types and times only); amber "Unusual behaviour" line in the limits card while active ("compared with this sensor's own normal readings, not a safety limit"); amber shaded spans and dotted ticks on the 24 h chart; **WARNING / ALARM dashed lines on the dose-rate charts only when the axis reaches the level** (user choice — at ~0.13 µSv/h none shows). Deployed with `tools/anomaly_deploy.sh`: ingest `00005-9m5`, public `00005-cn5`, both Hosting sites; verified live (normal, no anomaly, no false alarm after deploy) and with mock data locally (warning case, spans, tick, in-range WARNING line; light and dark).
- **Never shows:** device id/serial, MACs, IPs, collector/AP names, location (battery shown since 2026-12-16, see above). **Verified live 2026-12-11 20:31 CR:** HTTP 200, 10 keys only, no identifying string (serial, MAC, IPs, collector, battery, project id, AP names, e-mail); page Online 0.129 µSv/h, 2.811 µSv today (1,228 min), 24 h chart. A "typical natural background" comparison was left out deliberately (no cited source yet).
- **Dose accumulated per hour chart (✅ live 2026-12-14 23:4x CR, user-requested):** bar chart under the 24 h dose-rate chart, "Dose accumulated per hour, last 24 hours" — the private dashboard's hourly chart on the public page. Built in the page from the API's existing `series_15min[].dose_uSv` (sum of per-minute dose-counter increments), grouped into local hours; no API change, Hosting-only deploy. Hours with < 55 minutes of data are drawn lighter (tooltip: "N of 60 minutes present"); follows the µSv ↔ µR switch. Verified live: 24 bars of ~0.13–0.15 µSv/h, consistent with the ~0.13 µSv/h rate; µR view 0–20 µR. Note on the page: coarse at background levels.
- **Unit switch µSv/h ↔ µR/h (✅ live 2026-12-14, built 2026-12-12, user-approved; verified: 0.130 µSv/h → 13.0 µR/h, 2.501 µSv → 250.1 µR, all three charts and axes switch):** one switch in the page header changes the tiles (rate, dose today) and all three charts, including axes and tooltips; the choice is remembered per browser (`localStorage`, also `?units=uR`). It is a **display conversion on the page only**, 1 µSv = 100 µR (`R_PER_SV` in `public-page/public/app.js`, the usual dosimeter convention); the API, Firestore and BigQuery stay in µSv. The PM1630's own Sv→R factor has not been checked (user chose to release with 100; to confirm with open item 3), and the page footer says µR is converted, not measured.
- **Long-range charts (✅ live 2026-12-12, user-approved):** two more charts below the 24 h one, 30 days of 1-hour averages and 3 months (90 days) of 6-hour averages, buckets aligned to local time (America/Costa_Rica, no DST). Source: **BigQuery `pm1630.raw_batches`**, not Firestore (minutes expire at 30 days; reading 30 days of minutes on every cold start would be ~43,000 docs). One parameterised query reads only the per-batch summary columns (`batch_ts`, `device_id`, `rate_mean_uSvh`, `rate_max_uSvh`, `dose_increment_uSv`), never the nested `readings` array; partition-pruned on `batch_ts`; duplicate batches collapsed per `batch_ts`; `maximum_bytes_billed` 500 MiB; refreshed at most every 15 min and only while the page is requested; on a BigQuery error the last good series is kept (24 h view unaffected). New JSON keys `series_30d_1h`, `series_90d_6h` (`null` = not available). The charts say "data available since …" while history is shorter than the window. Known gap: 2026-12-10 19:06 → 12-11 ~18:50 CR is missing from BigQuery and shows as a gap until open item 27 is done. **Shared GCP change:** SA `pm1630-public` gets `roles/bigquery.dataViewer` on dataset `pm1630` only (`GRANT … ON SCHEMA`) and `roles/bigquery.jobUser` on the project (runs jobs, no data access; OSL's `location` dataset stays unreadable). **Verified live 2026-12-12 17:12 CR** (`tools/public_long_charts_deploy.sh`, run in Cloud Shell): schema columns present; dry run 64,721 bytes; grants applied; Cloud Run revision `pm1630-public-00002-ltn` + Hosting released; JSON has `series_30d_1h` (24 points) and `series_90d_6h` (4 points), both from 2026-12-12 00:00 UTC (= when BigQuery history resumed); device id not in the response; log `long series refreshed … 10485760 bytes billed` (BigQuery's 10 MB minimum per query); page shows the three charts with "data available since Dec 11".

### Meraki off switch (two levels)

1. `config/public.show_meraki = false` → API stops serving Meraki fields, dashboards hide them — immediate.
2. Bridge setting `FORWARD_MERAKI=false` → Meraki data stops leaving the lab at all.

### Public page rules

- Shows: current dose rate, 24 h / 30-day / 3-month charts, dose received today, "last updated N min ago", collector online/offline.
- Never shows: MAC addresses, IPs, Meraki AP names/MACs, the site's location or AP names that could identify the residence (public labels like "AP-1/AP-2" only if Meraki is shown publicly at all).
- Permanent banner: *"Proof of concept — device decode reverse-engineered, not calibrated; not for safety decisions."*
- If the lab is offline (e.g. power outage) the page stays up and shows the reading age.

### Build phases

| Phase | Deliverable | Owner |
|---|---|---|
| P0 | Verify GCP state read-only (`gcloud`): project, region, enabled APIs, Firestore mode, existing Cloud Run / Pub/Sub | this project |
| P1 | Cloud Run `pm1630-ingest` + Firestore schema + device token in Secret Manager; tested with `curl` | this project |
| P2 | Proxmox LXC + read-only MQTT user `gcp-bridge` — ✅ 2026-12-10 | **homelab** |
| P3 | `gcp-bridge` service (Python, systemd): subscribe, 60 s batches (raw + summary), local buffer/replay, immediate alarm/offline events — ✅ live 2026-12-10 | this project |
| P4 | Pub/Sub topic + BigQuery subscription (history) — ✅ flowing since 2026-12-11 (subscriptions recreated, never expire) | this project |
| P5 | Private dashboard (Firebase Hosting + Auth, realtime) — ✅ live 2026-12-11 (`dashboard/`, site `pm1630-dashboard`) | this project |
| P6 | `pm1630-public` endpoint (cached) + public page — ✅ live 2026-12-11 (`https://pm1630-public.web.app`) | this project |
| P7 (later) | Meraki AP observations of the PM1630, with the two-level off switch | this project |


## Mobile App — Real-Time Personal Exposure Monitor & Global Exposure Map

*Revised 2026-09-26 — replaces the 2026-08-21 "circulation tracking & heat-map" design (zone-based, fixed-Pi collector, server-side Meraki correlator). Decisions below were stated/confirmed by the user 2026-09-26. Design-level only — nothing built.*

### Purpose & audience

- **Real-time personal radiation exposure detection** for people who work with radiation-producing equipment — hospitals (X-ray departments) and any organisation that uses X-ray for imaging or scanning (industrial radiography, security screening, etc.). The goal is to warn the person **within seconds/minutes** of an exposure, not in a dosimetry-badge report weeks after the fact.
- The map is a secondary output: a **global exposure map** built from GPS-tagged samples, including while travelling (flights included).
- Platforms: **iOS and Android**.
- Role: **Supplementary early-warning tool** alongside the legal dosimeter of record (TLD/OSL badge) — not a replacement for it until the decode is formally verified and the device's calibration is documented (see Known limitations).

### Dosimetry model (decided 2026-09-26)

Dose (µSv) = dose rate (µSv/h) × time. Dose **does** accumulate (regulatory limits are cumulative — ICRP: 20 mSv/yr occupational averaged over 5 years, 1 mSv/yr public); dose **rate** is the early-warning signal for how fast it's accumulating right now. The app uses three distinct signals and never averages dose rate over a map area:

| Signal | Used for | Evaluated where |
|---|---|---|
| **Dose rate** (µSv/h), every device notify | Instant alarm — "you are in a hot area now" | On the phone, immediately, works offline |
| **Dose increment** (µSv received since previous sample) | What *this moment at this place* added to the person — the unit of the exposure map | Stored per sample with time + position |
| **Cumulative dose** per shift / day / trip / year | Limit tracking and cumulative alarms | Phone (live) + cloud (authoritative history) |

- **Dose increment is taken from the device's own cumulative `dose` counter** (Δ between consecutive readings), not computed as dose_rate × Δt. The PM1630 integrates internally, so this is more accurate and survives gaps: if BLE drops for N minutes, the next reading's Δ still contains the dose received during the gap — that chunk is stored with `position_quality = "unknown"` rather than lost. If Δ < 0 (device counter reset by the user), start a new segment and flag it.
- **Exposure map weight = dose increment**, so two minutes near a source outweighs one second passing it. Display aggregations (per trip, per day, per map cell) **sum** increments; they never average rates. Dose rate is still shown per point (colour/tooltip) for context.
- **`drStatistics`** (device statistical uncertainty, %) is stored on every sample and used to down-weight/flag noisy low-count readings — relevant at normal background levels.
- **Sampling cadence:** alarms evaluated on every device notify; samples persisted every *X* seconds (configurable; proposed default 10 s) **plus immediately on any alarm-state change**. Measured device notify cadence: ~1/s (2026-09-26). **Counter resolution caveat (observed 2026-09-26):** at background the float32 dose counter moves in lumps of ≈ 0.00006 µSv and stays flat for seconds at a time, so per-second counter deltas are unusable at background — compute increments from counter deltas over longer windows (e.g. ≥ 60 s) or when the rate is elevated, and from dose rate × Δt for short intervals; reconcile the two so the summed increments track the counter over time. See Scripts → Dose-counter resolution.

### Positioning (decided 2026-09-26)

| Context | Source | Stored as |
|---|---|---|
| Anywhere (global, incl. travel) | Phone GNSS/GPS — primary | `source: "gps"`, `accuracy_m` |
| Checkpoints — **Site A/B MR33s only, for now** | App detects the MR33 **iBeacon advertisements** (see Meraki section §3) | `source: "meraki_beacon"`, `checkpoint_id` |
| Indoors, no GPS, no checkpoint | OS network location | `source: "network"`, low confidence |
| No fix at all | — | `position_quality: "unknown"` (dose still recorded) |

### Flights & travel (decided 2026-09-26)

- User observation: dose rate spikes for the duration of a flight. This is expected — cosmic radiation at cruise altitude is typically ~10–50× ground level. **Flight readings are kept, alarmed and mapped like any other reading** until confirmed harmless.
- Caveat to display, not hide: a photon dosimeter likely **under-reports** total aircrew-type dose (the neutron component is largely not detected), so flight segments are labelled "likely underestimated — lower bound".
- Airplane mode: GNSS (receive-only) and BLE keep working; uploads don't → **local buffer on the phone**, sync after landing, alarms still fire locally. Flight segments auto-flagged from GNSS altitude/speed (proposed: altitude > 3,000 m or ground speed > 250 km/h), `flight: true`.

### Alerting & roles (decided 2026-09-26)

- **Recipients: the user AND their organisation's supervisor / radiation safety officer (RSO).**
- **Thresholds are set per organisation** (by the RSO/admin), not hard-coded — exposure limits and investigation levels differ by country and employer. Types: dose-rate alarm (instant) and cumulative alarms (shift / day / trip / year).
- **Local first:** the phone alarms the user immediately from its own threshold check — no cloud dependency, works offline and in flight.
- **Escalation:** when online, the alarm event goes to the cloud and n8n notifies the supervisor/RSO. Alarms raised offline escalate on reconnect **with their original timestamp and position**.
- Data model: organisation → RSO/supervisor(s) → users → devices (PM1630 serials). An RSO sees their own organisation's users only.

### Backend (decided 2026-09-26): reuse the GCP "Location and scanning" stack

```
PM1630 ──BLE──▶ Phone app (iOS / Android)
                 ├─ local alarms (dose rate + cumulative)        ← real time, offline-safe
                 ├─ GPS fix  /  MR33 iBeacon checkpoint (Site A/B)
                 ├─ local buffer (flights, no signal)
                 └─ HTTPS + Firebase Auth ──▶ Cloud Run ingest ──▶ Pub/Sub ─┬─▶ Firestore  (live state, alarms, org config/thresholds)
                                                                            ├─▶ BigQuery   (sample history, exposure map, reports)
                                                                            └─▶ n8n        (supervisor / RSO notifications)
```

- **HTTPS, not MQTT**, from the phone: GCP no longer has a managed MQTT service (Cloud IoT Core was retired in 2023), and HTTPS + Firebase Auth works through any mobile/hotel/airport network. Firestore's SDK offline persistence can double as the flight buffer.
- **The homelab broker is not the collection point for the app.** It stays for the fixed Pi area monitor and the Meraki MQTT lab cross-check only.

### Sample record (proposed)

```json
{
  "org_id": "…", "user_id": "…", "device_serial": "{{PM1630_SERIAL}}",
  "ts": "2026-09-26T14:03:10.120Z",
  "dose_rate_uSvh": 0.128, "dose_total_uSv": 873.91, "dose_increment_uSv": 0.0004,
  "dr_statistics_pct": 12, "battery_pct": 99, "flags": 0,
  "lat": 9.9347, "lng": -84.0875, "alt_m": 1150, "accuracy_m": 8,
  "source": "gps", "checkpoint_id": null, "position_quality": "good",
  "flight": false, "segment_id": "…", "alarm_state": "none"
}
```

### Relationship to the Raspberry Pi collector

- The phone is the collector of record for a **worn** PM1630. `pi-pm1630` becomes a **fixed area monitor** (a unit mounted in one place), a separate mode.
- The PM1630 accepts one BLE connection at a time, so a given unit is on either the Pi or a phone, never both.

### Privacy/HR flag

Stronger than before: the app now records **GPS position globally, including during travel**, not just work-zone presence. Needs (a) sign-off from whatever governs employee monitoring at each customer organisation (HR, legal, possibly a union agreement), separate from the radiation-safety/biomed/IT-security review; (b) explicit user consent and a clear on/off state; (c) a decision on what the supervisor/RSO sees — dose + alarms vs. precise location history. "The dose data is fine to collect" and "where the person went is fine to collect" remain separate approvals.

### Status

Design decisions recorded 2026-09-26. Nothing built. Next: the Meraki homelab verification (inventory, MR33 beacon broadcasting + scanning together) — see Meraki section §8 — then app scaffolding (BLE collector + local alarms first, map last).

## Meraki Integration Architecture — Existing MR33 / MR18 Infrastructure

*Added 2026-09-26, design-level — nothing here is built or verified yet. Revised later the same day after the app redesign: checkpoints now come from MR33 beacon broadcasting detected by the app (§3–4); MQTT is a lab cross-check, not the positioning path.* Scope: how to use the existing Cisco Meraki APs (MR33 ×2 at Site A — Rancho + Aparta, confirmed by user 2026-09-26 — plus one MR18) and the Meraki interfaces — **MR MQTT Data Streaming**, **Scanning API v3**, and the **Dashboard REST API v1** — to supply the positioning layer and to automate configuration/inventory/health. Sources: the two PDFs in this project (`MR MQTT Data Streaming.pdf`, `Meraki Location Analytics.pdf`), Meraki's MQTT doc page, the Dashboard API reference, Meraki's EOL and firmware-restriction pages (links at end of section).

### 1. Hardware reality check

| | **MR33** (Aparta AP, Site A · AP Pool JoTe at Quinta JoTe, likely MR33 — confirm with `meraki_inventory.py`) | **MR18** (Rancho AP, Site A) |
|---|---|---|
| Wi-Fi | 802.11ac Wave 2, 2×2 | 802.11n, 2×2 |
| Dedicated scanning radio | ✅ dual-band (WIDS/WIPS, spectrum, location analytics) | ✅ dual-band (WIPS/spectrum) |
| BLE radio | ✅ 2.4 GHz BLE, beacon + scanning | ❌ none |
| Max firmware | **MR 30.x** | **MR 26.x** |
| MR MQTT streaming (needs Wave 2+, IoT radio, MR ≥ 28, MR Advanced license) | ✅ capable (and already live in the homelab on `homelab/telemetry/ble/meraki`) | ❌ fails firmware + no IoT radio |
| Scanning API v3 (needs Wave 2+, MR ≥ 27) | ✅ Wi-Fi + BLE | ❌ |
| End-of-Sale / **End-of-Support** | May 7 2021 / **Jul 21 2026 — already passed** | Feb 13 2017 / **Mar 31 2024 — passed** |

Consequences:

- **The MR33s carry the whole design** — one per site: Aparta AP at Site A and (likely) AP Pool JoTe at Quinta JoTe (corrected 2026-10-10; earlier text said 2× MR33 at Site A). They are the only APs here that can see BLE at all. Past EoS they keep working and stay dashboard-manageable, but receive no more support or security patches — acceptable for the homelab POC, **not** something to present as a hospital deployment target.
- **The MR18 (Rancho AP) has no role in positioning.** No BLE, stuck on MR 26 (below both MQTT's 28.x and Scanning API v3's 27.x floor). It is in the same Site A network as the Aparta MR33; Meraki's doc notes the MQTT option may not appear when a network contains non-supporting APs, but MQTT streaming is already live from the Aparta MR33 (homelab 6.3a), so this hasn't blocked it. Useful only as Wi-Fi coverage.
- **One BLE-capable AP per site is far below Meraki's 3-AP threshold.** Scanning API v3 and the dashboard Location Heatmap only compute x/y when a client is heard by ≥ 3 APs (firmware 26.1+); below that v3 returns only `nearestApMac`/`nearestApRssi`. With one MR33 per site the achievable result is **presence per site** (heard by Aparta = at Site A, heard by Pool AP = at Quinta JoTe) — no "closer to A or B" inside a site. Enough to validate the pipeline and checkpoint entry/exit, not positioning accuracy.

### 2. The three Meraki data paths — which does what

| | **MR MQTT streaming** | **Scanning API v3** | **Dashboard REST API v1** |
|---|---|---|---|
| Direction | AP → your broker directly (local, no cloud hop) | Meraki cloud → HTTPS POST to your receiver | You → `https://api.meraki.com/api/v1` (pull) |
| Data | Raw per-AP observations: RSSI, client MAC, AP MAC, AP serial, timestamp, radio, network ID, raw payload, + iBeacon UUID/major/minor | Per-client aggregate: x/y + lat/lng + variance + floor plan (≥ 3 APs), `rssiRecords` per AP, nearest AP | Config, inventory, AP coordinates/floor plans, device status, BLE clients (history, ≤ 7-day lookback) |
| Cadence | Publish frequency configurable, min **1 s**; each client published once per cycle | ~1 min, plus 1–2 min delay (Meraki: "not a real-time location service") | On demand; rate-limited |
| Filters | BLE type (None/iBeacon/Eddystone/Unknown), MAC allow list, UUID allow list, RSSI hysteresis | Radio type per receiver (WiFi / BLE) | n/a |
| Transport security | None or **TLS** (CA cert upload) | HTTPS + shared secret + validator | HTTPS + API key |
| Fit for this project | **Lab cross-check** of what the APs observe (was: primary positioning signal, before the 2026-09-26 app revision) | Later, once ≥ 3 APs exist (hospital) — gives Meraki-computed x/y for free; overlaps the separate "Location and scanning" project's receiver work | **Automation + reference data** — provisioning, checkpoint lookup table, health, quick verification |

**Recommendation (revised 2026-09-26):** checkpoints via **MR33 beacon broadcasting detected by the app** (§3); Dashboard API for automation and the checkpoint lookup table; MQTT as a homelab cross-check; Scanning API v3 deferred until there are ≥ 3 BLE-capable APs covering each area of interest.

### 3. Collector mobility — resolved 2026-09-26

The phone app is the collector for a worn PM1630; the fixed Pi is a separate area-monitor mode (see Mobile App section). For checkpoints, the direction is **reversed** from the earlier design: instead of the APs tracking the device and a server joining the data, the **MR33s broadcast Meraki iBeacons** (Bluetooth settings: `advertisingEnabled: true`, `majorMinorAssignmentMode: "Unique"` → each AP gets its own major/minor under the network UUID) and the **app detects them** to know "at checkpoint Rancho/Aparta".

Why: works on the phone with no server-side join and no connectivity; no infrastructure-side tracking of the device's MAC; removes the dependence on the PM1630's own advertising behaviour (does it stop while connected? does its MAC rotate?). Unverified: that an MR33 advertises beacons **and** scans (for MQTT) at the same time — the datasheet lists "beacon and BLE scanning support" but not explicitly concurrent. First item in §8.

Platform note: iOS region monitoring for iBeacons works in the background (entry/exit events); continuous ranging is foreground-only or brief — fine for checkpoint entry/exit, not for continuous RSSI.

### 4. Meraki's role after the app revision

- **App path (product shape):** PM1630 → phone ← MR33 beacons; phone → GCP (Mobile App section). **No Meraki-to-cloud dependency** on the critical path.
- **Checkpoint table from the Dashboard API:** `GET /devices/{serial}/wireless/bluetooth/settings` gives each AP's beacon UUID/major/minor; combined with `GET /networks/{networkId}/devices` (name, lat/lng, tags) this produces the checkpoint lookup `(uuid, major, minor) → checkpoint_id, name, lat/lng` loaded into the app/backend config — automatable, no manual transcription.
- **Lab cross-check (homelab only):** MR MQTT → homelab broker keeps showing what the APs observed, to validate the app's checkpoint claims during testing. The earlier server-side correlator (join dose + MQTT RSSI by MAC/timestamp) is **no longer on the critical path** — optional lab tool only.
- **Scanning API v3 → Cloud Run receiver** (the "Location and scanning" stack already has this pattern): optional later, once sites have ≥ 3 BLE-capable APs; 1–3 min latency makes it unsuitable for alarms anyway.

### 5. MR MQTT settings to use (Wireless > IoT radio settings)

| Setting | Homelab test | Notes |
|---|---|---|
| Broker security | **TLS**, CA = homelab AD CS root, port 8883 | Closes the plaintext gap on the AP→broker leg; mosquitto 8883 already listening (per handoff §4). Needs a broker user with write-only ACL on the Meraki topic. |
| Topic | keep existing `homelab/telemetry/ble/meraki` | Default is `meraki/v1/mr/<NetworkID>/<AP MAC>/<ble/wifi>/<Client MAC>/` if ever reset |
| Publish frequency | 1 s during tests | Raise later; message volume grows with clients × APs |
| Hysteresis | off during tests | Turn on later to cut volume |
| BLE type filter | **None** (PM1630 adverts are most likely classed "Unknown") → **iBeacon** for phone-tag mode | |
| MAC / UUID allow list | PM1630 MAC once confirmed stable; project UUID for phone tags | Also a **privacy control**: publish only project tags, never staff/patient personal devices |
| **BLE beacon advertising** (Bluetooth settings) | **Enabled**, `majorMinorAssignmentMode: Unique` | Checkpoint source for the app (§3). Check it coexists with scanning/MQTT (§8 step 1) |
| Constraints | BLE MQTT and ESL can't coexist in a network; needs MR Advanced license; Bluetooth scanning must be on | |

Exact JSON payload format isn't published in Meraki's doc — capture real messages from the live topic before writing any parser.

### 6. Dashboard API automation — endpoint map

Base `https://api.meraki.com/api/v1`, header `Authorization: Bearer <key>` (legacy `X-Cisco-Meraki-API-Key` also accepted). Use a key from a **read-only** dashboard admin for inventory/monitoring; a separate write-capable key only for provisioning. Handle HTTP 429 with `Retry-After` (the official `meraki` Python SDK does this automatically).

| Purpose | Method + path | Use here | Checked 2026-09-26 |
|---|---|---|---|
| Find org / network | `GET /organizations`, `GET /organizations/{orgId}/networks` | IDs for everything else | standard v1 |
| AP inventory + coordinates | `GET /networks/{networkId}/devices` | model, MAC, serial, firmware, lat/lng, `floorPlanId`, tags → checkpoint lookup table | standard v1 |
| Floor plans | `GET /networks/{networkId}/floorPlans` | floor plan image + corner coordinates → heat-map background | standard v1 |
| BLE scanning + beacon advertising | `GET/PUT /networks/{networkId}/wireless/bluetooth/settings` | assert `scanningEnabled: true`, `advertisingEnabled: true`, `majorMinorAssignmentMode: "Unique"`, `eslEnabled: false` | ✅ |
| Per-AP beacon IDs (checkpoint table) | `GET /devices/{serial}/wireless/bluetooth/settings` | each AP's `uuid`/`major`/`minor` → `checkpoint_id` lookup for the app | ✅ (endpoint exists; fields not re-checked) |
| MQTT broker as code | `GET/POST /networks/{networkId}/mqttBrokers` (+ `PUT …/{mqttBrokerId}`) | name, host, port, `authentication{username,password}`, `security{mode, tls{caCertificate, verifyHostnames}}` | ✅ (via Cisco Ansible module docs) |
| Quick "does Meraki see the PM1630?" | `GET /networks/{networkId}/bluetoothClients?timespan=86400&perPage=1000` | `mac`, `deviceName`, `lastSeen`, `seenByDeviceMac` — not real-time, ≤ 7 days | ✅ |
| Scanning API v3 receiver | `GET/PUT /networks/{networkId}/locationScanning`, `PUT …/locationScanning/httpServers` | `analyticsEnabled`, `scanningApiEnabled`; receivers with `scanningApiVersion: 3`, `radioType: "BLE"`, `httpServer{url, sharedSecret}` (PUT replaces the whole list) | ✅ |
| AP health | `GET /organizations/{orgId}/devices/statuses`, webhooks `…/webhooks/httpServers` + `…/alerts/settings` | AP-down → PRTG / n8n; a dead AP silently degrades positioning | standard v1 |
| Firmware check | `GET /networks/{networkId}/firmwareUpgrades` | assert MR ≥ 28 before relying on MQTT | standard v1 |

Not found in the API this pass: the IoT-radio **RSSI publisher** settings (topic, frequency, filters, allow lists) — treat them as dashboard-only until shown otherwise. "Standard v1" rows are long-standing endpoints not re-checked this session.

### 7. Hospital-deployment implications

- **AP hardware:** both models here are past EoS. A hospital pilot needs currently supported Wi-Fi 5 Wave 2+/Wi-Fi 6+ APs with an IoT radio, MR 28+, MR Advanced licensing — check Meraki's EOL list at the time.
- **Density:** Meraki recommends a site survey with tertiary coverage (≥ 3 APs) across every area where x/y is wanted.
- **Shielding:** X-ray rooms are typically lead-lined, which will heavily attenuate 2.4 GHz BLE/Wi-Fi. Expect RSSI positioning to behave as room-level zone detection, probably needing an AP inside or at each shielded room — a plausible expectation, not tested.
- **Privacy:** Meraki's cloud hashes MACs for Location Analytics, but MQTT delivers **raw MACs** to the local broker — allow lists (§5) are the control that keeps it to project tags only. Staff location tracking still needs its own HR/legal/union sign-off, separate from the radiation-safety/biomed/IT-security review (see Privacy/HR flag above).
- **Claims:** position estimates are coarse zone/dwell indicators layered over spot-validated (not calibrated) dose data — nothing here is clinically validated.

### 8. Verification plan (homelab: Aparta MR33 at Site A, AP Pool JoTe at Quinta JoTe)

1. Run `meraki_inventory.py` (read-only) → confirm AP models/firmware, `scanningEnabled`/`advertisingEnabled`, existing broker config.
2. **Beacon + scanning coexistence (critical for the app):** enable beacon advertising (Unique major/minor) on the Site A network while MQTT scanning stays on; at Site A, use a phone BLE scanner app (e.g. nRF Connect) to confirm the Aparta MR33 advertises an iBeacon with its own major/minor (repeat at Quinta JoTe for the Pool AP once its model is confirmed), **and** confirm `homelab/telemetry/ble/meraki` keeps flowing.
3. Optional (lab cross-check only): `bluetoothctl info <MAC>` → `AddressType` on `pi-pm1630`, and the connected-vs-stopped MQTT capture for the PM1630's own advertising. No longer blocking.
4. Then: app scaffolding — BLE collector + local alarms first, checkpoints second, map last.

Sources: [MR MQTT Data Streaming](https://documentation.meraki.com/Wireless/Operate_and_Maintain/How_Tos/Features_and_Integrations/MR_MQTT_Data_Streaming) · [Dashboard API v1](https://developer.cisco.com/meraki/api-v1/introduction/) · [Bluetooth Clients](https://developer.cisco.com/meraki/api-v1/get-network-bluetooth-clients/) · [Wireless Bluetooth Settings](https://developer.cisco.com/meraki/api-v1/get-network-wireless-bluetooth-settings/) · [Location Scanning](https://developer.cisco.com/meraki/api-v1/get-network-location-scanning/) · [Location Scanning HTTP Servers](https://developer.cisco.com/meraki/api-v1/update-network-location-scanning-http-servers/) · [Ansible networks_mqtt_brokers](https://docs.ansible.com/projects/ansible/latest/collections/cisco/meraki/networks_mqtt_brokers_module.html) · [Meraki EOL dates](https://documentation.meraki.com/General_Administration/Other_Topics/Meraki_End-of-Life_(EOL)_Products_and_Dates) · [Firmware version restrictions](https://documentation.meraki.com/Platform_Management/Product_Information/Compatibility_and_Firmware/Firmware_Upgrades/Product_Firmware_Version_Restrictions) · [MR33 datasheet](https://www.cloudwifiworks.co.il/datasheets/meraki_datasheet_mr33.pdf) · [MR18 specs](https://www.cloudwifiworks.com/mr18.asp)

## Known limitations (read before treating output as authoritative)

- The decode was derived by reverse-engineering a consumer/professional vendor app, not from Polimaster's official published documentation or a calibration certificate. Treat it as **spot-validated, not formally verified**.
- `mUnitFactor` behavior across different device unit settings hasn't been independently confirmed — see the byte layout table above.
- **µR/µR/h on the public page is a convention, not a measurement:** 1 µSv = 100 µR, adopted 2026-12-14 from the usual health-physics chain (1 R exposure in air ≈ 0.01 Gy = 1 rad soft-tissue absorbed dose; for X/gamma w_R = 1, so 1 Gy = 1 Sv; hence 1 R ≈ 0.01 Sv, 1 Sv ≈ 100 R). It is a rounding: 1 R deposits ≈ 0.0087 Gy in air and ≈ 0.0096 Gy in soft tissue, so the factor is good to roughly 5–15 % depending on medium and energy. The page labels µR values as converted.
- No authentication or encryption on this telemetry path yet (plaintext MQTT). Fine for a homelab test environment; not acceptable for anything touching a real hospital network without a security review.
- No patient data is or should ever be involved — this is device/environmental telemetry only (dose, dose rate, battery, device status).
- The app is designed as a supplementary early-warning tool, not the dosimeter of record; flight readings are a likely underestimate (neutron component largely undetected by a photon dosimeter).
- The homelab's Meraki APs (MR33, MR18) are past End-of-Support — fine for a POC, not a basis for any hospital deployment claim.
- **If this ever moves from POC toward real deployment in an actual hospital, involve the hospital's radiation safety officer, biomedical engineering, and IT security/compliance before it touches their network or informs any real safety decision.**

## Open items

1. **Shared decode module** — `pm1630_decoded.py` and `pm1630_mqtt_publish.py` currently duplicate the `decode()` logic. Candidate refactor into a shared `pm1630_protocol.py`, not yet done, low priority.
2. **`pm1630` MQTT credential rotation** — the password for this account was set up during this session's testing; track rotation status jointly with the homelab's `mqtt-vm-operational.md` Deferred items (that project owns the broker, so it owns the rotation record for now).
3. **`mUnitFactor` validation across unit settings** — not yet tested with the device configured to a different measurement unit. ~~Confirm the device's own µSv→µR factor~~ — **decided 2026-12-14:** 1 µSv = 100 µR is the project convention (health-physics approximation, see Known limitations); only re-check if the device itself is switched to R units.
4. ~~Pi-based telemetry capability~~ — **closed 2026-09-26:** verified live on `pi-pm1630` (see Scripts).
5. **Meraki infrastructure architecture** — designed 2026-09-26, see "Meraki Integration Architecture" section. Not yet built or verified.
6. ~~PRTG collector requirements~~ — **closed 2026-09-26:** retain, LWT and persistent connection + stall watchdog all in place on the Pi. PRTG itself remains homelab-side (Phase 5).
7. **Mobile app positioning approach** — decided 2026-09-26: GPS globally + MR33 beacon checkpoints at Site A/B (app-side detection), network location as low-confidence fallback. Supersedes the 2026-08-21 "Meraki telemetry + server-side correlator" default. Not yet built.
8. **Privacy/HR review for staff location tracking** — not yet initiated; scope grew 2026-09-26 to global GPS incl. travel, plus what supervisors/RSOs may see. Required before the app touches any real staff member's data — see Privacy/HR flag above and this project's instructions doc Sensitivity rules.
9. **Homelab verification test for Meraki-telemetry positioning** — *downgraded 2026-09-26 to an optional lab cross-check (no longer blocking; checkpoints now come from MR33 beacons, see item 14).* Three things it would answer (the 2026-08-21 design that motivated them has been replaced — see Mobile App section): (a) whether the PM1630 keeps advertising BLE while the collector script holds a GATT connection to it, (b) whether its advertised MAC is stable across sessions — *2026-09-26: strong evidence yes — the Pi has reconnected to `{{MAC_PM1630}}` for weeks without pairing, which BlueZ couldn't do if the address rotated; `AddressType` isn't printed by this BlueZ version,* also confirmed it advertises while disconnected (RSSI −27 dBm), (c) build a correlator script joining `homelab/telemetry/pm1630/data` readings with nearest-in-time `homelab/telemetry/ble/meraki` observations by MAC. Step-by-step plan in Meraki Integration Architecture §8. This is homelab-side testing work in support of this project — see that project's `homelab_build_plan_v5.md` and `ip-vlan-plan.md` for the corresponding homelab-side test item.
10. **Meraki AP density/layout for real hospital deployment** — even if the homelab test validates the pattern, a hospital deployment needs enough Meraki APs distributed through the X-ray department for meaningful RSSI differentiation. Not yet scoped — depends on actual department layout. See Meraki Integration Architecture §7 (≥ 3-AP rule, shielding, supported hardware).
11. **Run `meraki_inventory.py`** — read-only Dashboard API inventory (added 2026-09-26). Not yet run.
12. ~~Collector mobility decision~~ — **resolved 2026-09-26:** phone app is the collector for worn units; `pi-pm1630` is a fixed area monitor.
13. **Meraki MQTT broker leg over TLS** — switch the MR33 → mosquitto stream to TLS/8883 with the AD CS CA (§5). Homelab-owned config change; not started.
14. **MR33 beacon advertising + scanning coexistence test** — added 2026-09-26, blocking for app checkpoints. See Meraki §8 step 2.
15. **Mobile app build** (iOS + Android): BLE collector → local dose-rate/cumulative alarms → local buffer → GCP ingest → checkpoints → exposure map. Not started. Measure the device's actual notify cadence as part of the collector work.
16. **Organisation/threshold model** — per-organisation alarm thresholds set by RSO/admin; user + supervisor/RSO escalation via n8n; which default investigation levels to ship (if any) needs a radiation-safety source, not a guess.
17. **GCP ingest on the "Location and scanning" stack** — Cloud Run endpoint + Firebase Auth + Pub/Sub → Firestore/BigQuery schema for the sample record (Mobile App section). Not started.
18. **Flight handling** — auto-flag flight segments (GNSS altitude/speed), label as lower-bound, verify offline buffering through a real flight.
19. **Collector log polish (low priority)** — catch bleak's connect `TimeoutError` and log one line instead of a full traceback; behaviour unchanged (still exits for systemd retry).
20. **Handoff-doc corrections to pass back to ONC HQ Lab** — PM1630 is `Trusted: yes` / `Paired: no` (not paired); Pi reachable as `pi-pm1630.local` / `{{PI_PM1630_IP}}`, `pi-pm1630.lab.local` unconfirmed; collector now retains telemetry and has a stall watchdog (2026-09-26).
21. **Root cause of the Sep 24 BLE drop** — unknown; the watchdog makes it recoverable, but watch the journal for repeat `BLE disconnected` / connect-timeout patterns.
22. **Power-loss resilience (homelab-owned, optional)** — repeated site outages risk SD-card corruption (already happened once in Sep). Options if it becomes a problem: small UPS / pass-through power bank, read-only root (overlay FS), spare pre-flashed card. Persistent journal (capped) would also preserve evidence across reboots. Not pursued as of 2026-10-07 by user's choice.
23. **Real-time dashboard (GCP)** — added 2026-10-08, prioritised before items 11/14/15. Phases P0–P6 in the Real-Time Dashboard section. **P0–P6 done (2026-12-11); alerting gaps 25–26 closed. Next: open items 29–32, then P7 (Meraki view) / the mobile app.**
24. ~~**Homelab request: Proxmox LXC for `gcp-bridge` + read-only MQTT user `gcp-bridge`**~~ — **closed 2026-12-10:** CT built, MQTT user live (PM1630 topics only; the Meraki topic waits for P7). Original request: (read on `homelab/telemetry/pm1630/#`, `homelab/status/pm1630`, `homelab/telemetry/ble/meraki` and `/#`) — homelab-owned, needed for dashboard phase P3.
25. ~~**Collector heartbeat for PRTG**~~ — **closed 2026-12-11:** deployed on the Pi (script from commit `d8a00e4`, SHA-256 checked; `PRTG_PUSH_URL` in the EnvironmentFile, entered with `read -s`, never displayed). The probe takes pushes on **HTTPS 5051** only (self-signed; nothing listens on 5050). First attempt matched no sensor because the pasted token was 30 of 36 characters — `collector/prtg_push_check.py` shows the probe's `Matching Sensors` count and the token length without printing it. PRTG #15221 Up 20:24 CR with channels readings/min (59), dose rate, battery, uncertainty. Original item (added 2026-12-10) — the hub's `IoT push: pi-pm1630 heartbeat` sensor (HTTP IoT Push Data Advanced, down after 15 min without a push) has no sender. Add a small periodic POST from the collector, sent only while readings are flowing, so a "device not found" loop like Dec 3–10 alarms within minutes.
26. ~~**Backend "no data" alarm**~~ — **tested 2026-12-11:** collector stopped 19:55:02–19:59:02 CR → bridge `collector_offline` at 19:55:03 (status topic) and again at 19:58:57 (180 s stall rule), `collector_online` twice at 19:59:05–09; Firestore alarms + dashboard showed them, status back to Online; the first batch after the gap carried the outage dose (0.0108 µSv). Follow-up: item 32. Original item — the bridge now emits `collector_offline` after 180 s without readings; confirm the ingest turns it into a monitoring-center alarm and test it once (e.g. stop the collector for 4 min).
27. ~~**Lost BigQuery window 2026-12-10 19:06 → 12-11 ~18:50 CR**~~ — **closed 2026-12-14:** `tools/backfill_bq_from_firestore.sh` (Cloud Shell) loaded 1420 minute rows from the Firestore summaries into `raw_batches` with one BigQuery load job: `source = 'backfill-firestore'`, empty `readings` (raw ~1 Hz data for that window is gone; summary columns only), 2026-12-11 01:07:55 → 2026-12-12 00:47:56 UTC, 3.2297 µSv, 83,414 readings represented; the next live batch is 00:48:56, so no gap remains (public 30-day / 3-month charts included). Original item — optional backfill from the Firestore minute summaries (30-day TTL) into `raw_batches`/a summary table; raw ~1 Hz readings for that window are gone. Decide before ~2027-01-09.
28. ~~**Delete the Oct 8 `test-device` row**~~ — **closed 2026-12-17:** `tools/cleanup_test_device.sh` (preview, then `--apply`, Cloud Shell): 2 `raw_batches` rows deleted (0 left; BigQuery time travel keeps them 7 days), 0 in `alarms`, Firestore `devices/test-device` deleted (404); its minute summaries had already expired, no test alarms existed.
29. ~~**PM1630 battery drain under a permanent BLE connection**~~ (added 2026-12-11) — 98 % → 85 % in ~25 h; **51 % on 2026-12-14 18:36 CR** (PRTG #15221) — ~0.5 %/h, consistent with the first estimate; **77 % on 2026-12-16 ~20:45** (charged in between). Battery alarms now exist (≤ 20 % LOW, ≤ 10 % CRITICAL, 2026-12-16), so the next empty battery is announced. **Closed 2026-12-17 — routine decided by the user: charge the PM1630 once a week** (the battery lasts ~6–7 days from full to the 20 % LOW alarm at ~0.5 %/h), with the LOW (20 %) / CRITICAL (10 %) alarms as the safety net for a missed week. The permanent 1 Hz BLE connection stays (real-time is the project's goal); USB float power and BLE duty-cycling were considered and not chosen. (The low-battery alarm is done — thresholds were chosen by the user since no vendor-documented level was found.)
30. **Uncertainty ±1 % / flat minute band since the 2026-12-10 power-cycle** — compare with the device LCD and the vendor app; confirm whether the PM1630 switched averaging mode. Decode treated as spot-validated only.
31. ~~**Dashboard: acknowledge alarms**~~ — **closed 2026-12-14:** deployed and verified live (one allowed write, 8 forbidden writes refused; see P5). Original item — needs a narrowly scoped rules `update` on `alarms/{id}` (`acknowledged`, `acknowledged_by`, `acknowledged_at` only, viewer role) or a Cloud Run endpoint; then acknowledge the two Dec 10 offline alarms.
32. ~~**De-duplicate collector offline/online events**~~ — **closed 2026-12-14:** code `374446c`, unit-tested (6 scenarios), deployed to CT 205 23:17 CR (see P3); **live 4-minute collector stop passed 2026-12-17** (one offline, one online). — every outage yields two `collector_offline` (status topic + 180 s stall) and two `collector_online` events, so two alarms per outage; a deploy restart also produces a 2-second offline/online blip. Fix in the bridge: one offline per outage (whichever comes first), one online on recovery; optionally a short grace period (e.g. 30 s) before a status-topic offline becomes an alarm.
33. ~~**Lab → GCP freshness alarm**~~ — **closed 2026-12-17:** (a) hub PRTG REST Custom v2 sensor **"PM1630 data freshness (lab to GCP)" (#15305)** on device `pm1630-ingest (Cloud Run)` (#15216): `GET https://pm1630-public.web.app/api/public`, channel "Reading age" = `$.reading_age_s` (seconds), limits **Warning > 300 s, Down > 600 s**, 5-min interval (inherited), tags inherited (`pm1630`); first scan OK, 7 s — catches DC1/DNS, bridge, Cloud Run, Pub/Sub or Firestore failures end-to-end; note it also goes Down if the public page's off switch is set (no `reading_age_s`). (b) gcp-bridge CT 205 now resolves via DC1 then **1.1.1.1** (`pct set 205 --nameserver '{{DC1_IP}} 1.1.1.1'`, same lines written into the live `/etc/resolv.conf` PVE block, no restart; 1.1.1.1 reachable through the MX rule D6; `mqtt.lab.local` still via DC1). Both user-approved 2026-12-16. Original item (added 2026-12-14, after the DC1 outage): when the bridge cannot reach Cloud Run, readings pile up in its queue and nobody is told (the collector heartbeat to PRTG stays green). Options: hub PRTG check on the bridge journal / queue size (already on the hub list), and/or a GCP-side "no batch for > 10 min" check. Also ask the hub for a second resolver in CT 205 so one DC1 outage cannot stop the bridge.
