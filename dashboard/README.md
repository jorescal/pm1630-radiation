# Private dashboard (phase P5) — Firebase Hosting site `pm1630-dashboard`

Static page (no build step) that reads Firestore database `pm1630` live with the Firebase JS SDK.
Proof of concept: permanent "not calibrated, not for safety decisions" banner.

- **Config:** none in this repo. Firebase Hosting serves the project's web-app config at the reserved
  URL `/__/firebase/init.json`; `app.js` loads it at start.
- **Sign-in:** Firebase Auth, Google provider. Signing in alone grants nothing.
- **Access:** `firestore.rules` lets a browser *read* `devices`, `devices/*/minutes` and `alarms` only
  when the signed-in account's verified e-mail has a document `access/{email}`. Those documents are
  created with an admin credential (REST + `gcloud auth print-access-token`), never from a browser.
  All other writes from browsers are denied; Cloud Run `pm1630-ingest` uses the Admin SDK and is unaffected.
- **Acknowledge (2026-12-14):** the one browser write. A listed user may set `acknowledged=true`,
  `acknowledged_by=<own verified e-mail>`, `acknowledged_at=<server time>` on an alarm that is still
  unacknowledged — no other field, no undo, no create/delete.
- **Views:** collector status (online / offline / stale > 180 s), last dose rate + 1-min mean +
  uncertainty, device cumulative dose, battery, alarm state; dose rate per minute (mean line,
  min–max band, gaps not bridged) and dose accumulated per hour, 1/3/12/24 h; table view; latest alarms.

## Deploy (Cloud Shell, bash)

Short form (deploy + 403 checks): `bash tools/dashboard_deploy.sh {{GCP_PROJECT_ID}}` from the section clone.

```bash
P={{GCP_PROJECT_ID}}
git clone --depth 1 https://github.com/jorescal/pm1630-radiation ~/pm1630-radiation 2>/dev/null || git -C ~/pm1630-radiation pull --ff-only
cd ~/pm1630-radiation/dashboard
firebase deploy --only hosting,firestore:rules --project "$P"
```

Grant a viewer (Cloud Shell, as the project owner):

```bash
P={{GCP_PROJECT_ID}}; read -rp "Viewer e-mail: " EMAIL
curl -s -X PATCH -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" \
  "https://firestore.googleapis.com/v1/projects/$P/databases/pm1630/documents/access/$EMAIL" \
  -d '{"fields":{"role":{"stringValue":"viewer"}}}' | grep -E '"name"|error'
```

Remove a viewer: same URL with `-X DELETE`.
