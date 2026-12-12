# PM1630 Radiation Monitoring (Real-Time Exposure POC)

**Live demo (public, no login): https://pm1630-public.web.app** — current dose rate, dose recorded
today and a 24-hour chart from a fixed test unit, updated every minute.

A Polimaster PM1630 BLE dosimeter integrated end to end into an IoT and cloud pipeline: a Raspberry Pi
collector reads the device over Bluetooth Low Energy, a lab bridge forwards one batch per minute to
Google Cloud, and two web front ends show the data in near real time. A mobile app for worn units is
planned.

> **Proof of concept, not a validated or calibrated safety system.** The decode was reverse-engineered
> from the vendor app and spot-checked against the device display. Not for safety decisions. See
> "Known limitations" in `docs/pm1630-radiation-sensor.md`.

## Architecture (live since December 2026)

```
PM1630 ──BLE GATT──▶ Raspberry Pi Zero W ──MQTT──▶ Mosquitto broker (lab VM)
 (dosimeter)          collector (systemd)              │ read-only user
                      │ PRTG heartbeat                 ▼
                      ▼                       gcp-bridge (Proxmox LXC): 60 s batches,
                 PRTG (lab monitoring)        SQLite buffer, offline/stall events
                                                       │ HTTPS + bearer token (outbound only)
                                                       ▼
                                   Cloud Run pm1630-ingest ──▶ Firestore (live state, minute summaries, alarms)
                                                           └─▶ Pub/Sub ──▶ BigQuery (full ~1 Hz history)
                                                                      │
             Private dashboard (Firebase Hosting + Google sign-in, read-only Firestore rules) ◀┘
             Public page (Firebase Hosting → Cloud Run pm1630-public, aggregated, cached 60 s)
```

Highlights:

- **Protocol reverse engineering:** GATT UUIDs and byte layout recovered from the vendor's Android app.
- **Resilience:** systemd restart on BLE loss or stall, retained MQTT telemetry with a last-will status,
  a 7-day local queue in the bridge, outbound-only lab connectivity, dead-letter handling in Pub/Sub.
- **Monitoring and alarms:** PRTG push heartbeat from the collector, backend "no data" alarms
  (offline/stall), live status on both dashboards.
- **Security and privacy:** least-privilege service accounts, secrets moved machine to machine only,
  read-only Firestore rules with an allow-list, and a public page that serves aggregated values only
  (no device IDs, addresses or location).
- **Cost:** about two Firestore writes per device per minute; public viewers never read the database
  directly.

> This folder is a **section of the ONC HQ Lab hub** (`sections/radiation-sensor/`) and is also
> published as its own repository through `git subtree`. Identifying values are `{{TOKENS}}`.

## Layout

| Path | What it is |
|---|---|
| `docs/pm1630-radiation-sensor.md` | Technical source of truth: protocol, scripts, data plane, dashboard phases P0–P7, mobile app, Meraki, incidents, open items |
| `collector/` | `pm1630_mqtt_publish.py` (collector of record on `pi-pm1630`, with PRTG heartbeat), `prtg_push_check.py`, retired Mac-era scripts |
| `bridge/` | `gcp-bridge` LXC service (MQTT → Cloud Run), live since 2026-12-10 |
| `ingest/` | Cloud Run `pm1630-ingest` (batches, events, alarms) |
| `dashboard/` | Private dashboard (Firebase Hosting site `pm1630-dashboard`) and the Firestore security rules |
| `public-api/` | Cloud Run `pm1630-public` (aggregated, cached JSON for the public page) |
| `public-page/` | Public page (Firebase Hosting site `pm1630-public`) |
| `tools/meraki_inventory.py` | Read-only Meraki Dashboard API inventory |
| `docs/homelab-handoff.md` | Hub-side handoff written at the split (2026-09-09) |
| `docs/polismart_feature_analysis.md` | Vendor app feature analysis |
| `claude/project-instructions.md` | Full text of the Claude Project instructions. Paste it as a full replacement. |
| `CHANGELOG.md` | Every change to this section |

## Interface with the hub

The hub owns the broker, the Pi hardware and network, the `gcp-bridge` LXC and PRTG.
This section owns what runs on them and the GCP backend. See the hub's `docs/integrations/radiation-sensor.md`.
