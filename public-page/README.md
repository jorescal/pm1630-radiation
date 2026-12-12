# Public page (phase P6) — Firebase Hosting site `pm1630-public` + Cloud Run `pm1630-public`

No login. The page (`public/`) fetches one aggregated JSON document from `/api/public`, which
Hosting rewrites to the Cloud Run service `pm1630-public` (code in `../public-api/`). Responses are
cached 60 s (`Cache-Control: public, max-age=60, s-maxage=60`), so viewers never read Firestore.

**Shows:** sensor feed status (online / stale > 180 s / offline) and reading age, dose rate now
(1-min mean), dose recorded since local midnight (America/Costa_Rica), 24 h chart of 15-min averages
(Firestore), 30-day chart of 1-hour averages and 3-month chart of 6-hour averages (BigQuery
`pm1630.raw_batches`, refreshed at most every 15 min).
**Units:** a header switch shows µSv/h or µR/h (page-side conversion, 1 µSv = 100 µR; the API stays in µSv).
**Never:** device id/serial, MACs, IPs, collector or AP names, battery, location. Permanent
"proof of concept — not calibrated; not for safety decisions" banner.

**Off switch:** Firestore `pm1630` → `config/public` `{public_enabled: true|false, label: "..."}`.
Missing doc or `false` → the API returns `{"enabled": false}` and the page says "not published".

**Service account** `pm1630-public`: `roles/datastore.viewer`, conditioned to database `pm1630` only;
`roles/bigquery.dataViewer` on dataset `pm1630` only; `roles/bigquery.jobUser` on the project (run queries).
`--max-instances 1` keeps one in-memory cache of the last 25 h of minute summaries (incremental reads).

## Deploy (Cloud Shell, bash) — see the section doc for the exact block used
```bash
P={{GCP_PROJECT_ID}}
cd ~/pm1630-radiation && git pull --ff-only
gcloud run deploy pm1630-public --source public-api --region us-central1 --project "$P" \
  --service-account "pm1630-public@$P.iam.gserviceaccount.com" --allow-unauthenticated \
  --max-instances 1 --min-instances 0 --memory 256Mi --cpu 1 \
  --set-env-vars "GCP_PROJECT=$P,DEVICE_ID=pm1630-{{PM1630_SERIAL}}"
cd public-page && firebase deploy --only hosting --project "$P"
```
