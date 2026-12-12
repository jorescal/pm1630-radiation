# Changelog: radiation-sensor

Format: `YYYY-MM-DD [origin] summary`. Origin is `hub`, `section` or `import`.

- 2026-12-12 [section] **30-day / 3-month charts verified live** (17:12 CR): grants applied, Cloud Run `pm1630-public-00002-ltn`, Hosting released; 24 hourly + 4 six-hour points since BigQuery history resumed; 10 MB billed per refresh; no device id in the JSON.
- 2026-12-12 [section] `tools/public_long_charts_deploy.sh` (Cloud Shell one-shot: checks, dry run, grants, deploy, verify). Public page: 30-day (1-hour averages) and 3-month (6-hour averages) dose-rate charts added below the 24 h chart. `public-api/main.py` reads them from BigQuery `pm1630.raw_batches` (summary columns only, partition-pruned, de-duplicated, 500 MiB byte cap, refreshed ≤ every 15 min, last good result kept on error); `public-page/public/` draws three charts, shows "data available since …" and draws isolated points; ticks aligned to local time. `requirements.txt` + `google-cloud-bigquery`. **Shared GCP change:** SA `pm1630-public` + `bigquery.dataViewer` on dataset `pm1630`, + `bigquery.jobUser` on the project — recorded in the hub.
- 2026-12-11 [hub] `docs/pm1630-radiation-sensor.md` status banner: current-state line (P0–P6 done, both web front ends, PRTG heartbeat, next = open items 29–32) and the stale "PRTG itself not built yet" corrected.
- 2026-12-11 [section] `README.md` refreshed: live public demo link (https://pm1630-public.web.app) at the top, architecture diagram and highlights, folder table updated (bridge live, `dashboard/`, `public-api/`, `public-page/`).
- 2026-12-11 [section] `claude/project-instructions.md` full update: P6 public page live, alerting gaps closed (PRTG heartbeat, offline alarm tested), roadmap P0–P6 complete, next = open items 27–32.
- 2026-12-11 [section] **P6 public page live** — `https://pm1630-public.web.app`: Cloud Run `pm1630-public` (aggregated, cached 60 s, read-only SA conditioned to `pm1630`), Hosting site `pm1630-public`, `config/public` off switch ON. Verified: no identifying data in the public JSON. New `public-api/`, `public-page/`. **Shared GCP change** recorded in the hub.
- 2026-12-11 [section] Alerting gaps closed: collector heartbeat live on the Pi (PRTG #15221 Up, 4 channels; push port HTTPS 5051; `prtg_push_check.py` added after a truncated-token first attempt); "no data" alarm tested end to end (stop 4 min → offline alarms, dashboard, recovery). New open item 32 (duplicate offline/online events). **Hub interface change:** PRTG heartbeat sensor now fed — `docs/vms/prtg-vm-operational.md`.
- 2026-12-11 [section] `collector/pm1630_mqtt_publish.py`: optional PRTG heartbeat (`PRTG_PUSH_URL` in the EnvironmentFile) — every 60 s, only while readings flow, POSTs an HTTP IoT Push Data Advanced result (readings/min, dose rate, battery, uncertainty) to the PRTG probe (HTTPS 5051, self-signed); failures logged, never fatal. Tested locally against a mock endpoint (push, skip when no readings, unreachable endpoint).
- 2026-12-11 [section] **P5 private dashboard live** — Firebase added to the shared GCP project (irreversible, user-approved; Analytics off; Blaze), Google sign-in, Hosting site `pm1630-dashboard`, read-only Firestore rules on `pm1630` with an `access/{email}` allowlist (verified: unauthenticated reads 403; owner sees live data). New `dashboard/` (code, rules, README). Open items 29–31 (battery drain, ±1 % uncertainty, alarm acknowledge). **Shared GCP change** recorded in the hub coordination files.
- 2026-12-11 [section] `claude/project-instructions.md` full update: current state 2026-12-11 (bridge live, subscriptions restored, Firebase not enabled, PRTG sensors, collector incident), roadmap P2–P4 done / P5 next, never-expire subscription rule, record-in-repos-after-every-session rule, hands-on access notes.
- 2026-12-11 [section] P4: the three Pub/Sub subscriptions (`pm1630-readings-to-bq`, `pm1630-alarms-to-bq`, `pm1630-deadletter-hold`) had expired after 31 idle days; recreated with `--expiration-period=never` and the dead-letter subscriber role; batches land in BigQuery again. ~24 h of batches (Dec 10 19:06 → Dec 11 ~18:50 CR) never reached BigQuery. `docs/pm1630-radiation-sensor.md` (P1a, build phases, open items 23–28).
- 2026-12-10 [section] P3: `pm1630-bridge` deployed and live on `gcp-bridge` (first batch 19:07:57 CR). Incident: collector restart loop (PM1630 not found over BLE) for ≥7 days, fixed by power-cycling; documented with the alerting gap (open items 25–26). **Hub interface change:** gcp-bridge CT 205, MQTT user `gcp-bridge`, fixed IP for `pi-pm1630` — recorded in the hub (`docs/integrations/radiation-sensor.md`, `docs/coordination/`).
- 2026-12-11 [hub] `claude/project-instructions.md`: coordination protocol (read the hub's docs/coordination/ change log, dependency register and claims; check before changing anything shared; send change rows back as a hub interface change).
- 2026-12-10 [hub] `claude/project-instructions.md`: added the shared lab-facts rule (the project also syncs the hub's `docs/network/lab-facts.md`).
- 2026-10-14 [hub] Lab firewall rebuilt: the Site A inter-VLAN policy now lives in the MX Outbound table. For this section: the lab Servers VLAN (broker, `pi-pm1630`, planned `gcp-bridge`) can reach only the lab DNS/AD server among other lab VLANs, plus the Internet (HTTPS to Cloud Run unchanged). Broker traffic is same-VLAN and unaffected. No action needed here.
- 2026-10-10 [import] Imported all 16 knowledge files and the instructions from the Claude
  Project "Radiation Sensor" (export 2026-10-10). The duplicate `claude/polismart_feature_analysis.md`
  (byte-identical) was dropped. Identifying values tokenized. `ingest/` matches the copy
  in `~/pm1630-ingest` (the only difference is one comment).
- 2026-10-10 [section] Instructions: the user's 2026-10-10 refresh of `pm1630_hospital_poc_project_instructions.md`
  (GCP backend, dashboard phases P0–P7, the `gcp-bridge` plan, the alarm model) is now the single
  `claude/project-instructions.md`. Two edits: the last "Relationship" bullet (which still called `~/onc-hq-lab`
  a public empty scaffold) was replaced with a Repository/sync bullet, and a tokens rule was added. The stale
  2026-09-26 `project-instructions-pending.md` was removed. **Open conflict:** these instructions say "Site A has
  2× MR33 plus one MR18", but the hub's `ip-vlan-plan.md` lists Site A as Rancho AP (MR18) + Aparta AP (MR33),
  and AP Pool JoTe (Q2PD serial, same family as the MR33) at Site B. Needs a dashboard check.
- 2026-10-10 [hub] AP inventory corrected (user-confirmed): one MR33 per site — Aparta AP (Site A) and AP Pool JoTe
  (Quinta JoTe, likely MR33, to confirm) — plus the Rancho MR18 at Site A. Updated `claude/project-instructions.md`
  and `docs/pm1630-radiation-sensor.md` (data-plane diagram, Meraki §1 table and consequences, §8 plan). Design
  consequence: presence per site only, no "closer to A or B" inside Site A. Resolves the open conflict above.
  The Claude Project was updated to match (instructions, both knowledge files).
- 2026-10-10 [hub] Hub approved the `gcp-bridge` LXC placement: proxmox-a, VMID 205, IP {{GCP_BRIDGE_IP}} (VLAN 30).
