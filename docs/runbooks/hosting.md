# Hosting Lamikraft One

## As deployed (2026-12-02): Vercel Services + Supabase

Railway refused the project (the account's trial had expired and needs a paid plan), so the demo went live on free
tiers instead. The Railway plan in the rest of this file is kept for when the owner buys a Railway plan.

```
browser ──https──> Vercel project lamikraft-one (bom1), one deployment, repo-root vercel.json
                     /api/*  ──> service "api"   (container from backend/Dockerfile, uvicorn, 1 worker)
                     /*      ──> service "web"   (apps/one Next.js; binding LK_API_INTERNAL_URL -> api)
                     daemon "worker" (same image, python -m app.worker, 1 instance in bom1, 1 GiB)
                   Supabase project "Lamikraft One (demo)" (ap-south-1)
                     Postgres: database lamikraft_one, roles lk_owner / lk_app, via Supavisor
                               aws-1-ap-south-1.pooler.supabase.com, user "<role>.<project ref>":
                               the app on 6543 (transaction mode), migrations and seeds on 5432 (session mode)
                     Storage:  private bucket lamikraft-files over the S3 protocol (session-token auth with the
                               project's anon key; an RLS policy on storage.objects limits that role to the bucket)
```

- Variables live in the Vercel project (Production): `LK_ENV=production`, `LK_PG_HOST`, `LK_PG_PORT=6543`,
  `LK_DB_TRANSACTION_POOLER=true` (no prepared statements; session mode allows only 15 clients, which two
  overlapping deployments exhaust), `LK_DB_*` (users carry the `.<project ref>` suffix the pooler needs),
  `LK_DB_POOL_SIZE=2`, `LK_SECRET_KEY`, `LK_DATA_ENCRYPTION_KEYS`,
  `LK_PUBLIC_ORIGIN=https://lamikraft-one.vercel.app`, `LK_TRUSTED_PROXY_HOPS=1`, `LK_STORAGE_BACKEND=s3`, `LK_S3_*`,
  `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN`, Demo modes for AI, WhatsApp and email.
- The roles and the database were created with SQL (SCRAM verifiers computed client-side), then `lk db migrate`
  ran from a workstation against the session pooler (port 5432) with the same secrets.
- Company and accounts: the hosted database `lamikraft_one` holds the real company **Lamikraft** (`company_key`
  `lamikraft`, `is_demo=false`) and no demo world. The team signs in with demo accounts on the reserved
  `demo.lamikraft.test` domain that share one password (the owner's to hand out; not in the repository): neelaj (admin),
  sahil (admin and management, from 2026-12-02), priya (management), priyanka.khanna, akshay.khanna, priyanka.chatterjee,
  priyanka.royrudra and sharman (sales, own leads), francis and anirudh (operations), raj (procurement). They were
  created with the provisioning calls `lk admin create-first` uses, because that command refuses once any company
  has an administrator. Replace them with invitations to real emails (Settings › People) when the owner sends them.
- Two-step sign-in: administrators are asked to set up an authenticator app at every sign-in, but the Lamikraft sign-in
  policy has "Allow skipping the authenticator set-up at sign-in" on (`security_policy.mfa_setup_skippable`, Settings ›
  Company › Sign-in policy), so they can choose "Skip for now". Actions flagged for MFA (role and permission changes)
  still ask for a code. Turn the switch off once the admins have set up their apps.
- Leads: `LamiKraft Leads.xlsx` imported with `lk import leads --company lamikraft --as neelaj@demo.lamikraft.test`
  and the four "Asign To" names mapped to the sales accounts. Samples, products and proforma history are entered in
  the app one by one (meeting decision, `docs/meetings/2026-11-12-sales-crm-scope-and-phases.md`).
- The first database, `lamikraft`, still holds the Crown Decor demo world seeded on the first day; nothing points at
  it. Drop it from the Supabase SQL editor when convenient (`DROP DATABASE lamikraft WITH (FORCE)`).
- A private copy of the production secrets lives in `~/.lamikraft-dev/hosted-secrets.env` on the build machine:
  the Vercel team stores production variables as write-only secrets, so they cannot be pulled back.
- `apps/one/next.config.ts` serves images unoptimized when `VERCEL=1`: a Next.js service of a multi-service
  deployment has no `/_next/image` optimizer.
- Deploy: `vercel deploy --prod` from a clean `git archive HEAD` export, so `.env` never leaves the machine. The api
  container runs `backend/start.sh` (Vercel ignores `command` for a service; only daemons honour it), which starts
  one uvicorn process and does not migrate unless `LK_MIGRATE_ON_START=1`: run `lk db migrate` against the pooler
  before deploying a revision that adds a migration. A new api container must accept connections within ~25 s;
  migrating on start plus two uvicorn processes took 24–26 s and failed requests on 2026-12-15.
- File storage credentials: set `LK_S3_ACCESS_KEY_ID` and `LK_S3_SECRET_ACCESS_KEY` (Supabase › Storage › S3
  connection, the same pair as `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`). The API container receives no `AWS_*`
  variables on Vercel (the worker daemon does), so without them every picture fails with `NoCredentialsError`
  (2026-12-16). `LK_S3_SESSION_TOKEN` only if the pair needs one.
- Warm instances: the worker's `system.keep_warm` job requests `/api/v1/health/live` and `/login` every 4 minutes in
  production so an idle API or web instance is rarely cold; its result shows the status and seconds of each.
- Free-tier limits: Vercel Hobby includes 420 GB-hours of daemon memory a month and the smallest daemon is 1 GiB, so
  the worker runs out after about 17 days (scale it with `vercel daemons scale worker bom1=0|1`); Supabase pauses a
  free project after a week without traffic. Moving to paid Railway or Vercel Pro removes both.

## Original plan (Vercel + Railway)

Decided 2026-11-25 (CRM programme module 6): the web app (`apps/one`) on **Vercel**, the API, the worker and
**Postgres on Railway (Singapore)**, files in an S3-compatible bucket, first on a free `*.vercel.app` address. The browser
only ever talks to the Vercel address: Next rewrites `/api/*` to the Railway API, so cookies, CSRF and Origin checks
stay same-origin.

```
browser ──https──> Vercel (apps/one, Next.js, region bom1)
                      │  /api/*  (rewrite, baked in at build)
                      ▼
                   Railway (Singapore): api  ── private network ──>  Postgres 17
                                         worker ──────────────────┘
                   files: S3-compatible bucket (Railway bucket or Cloudflare R2)
```

Never commit credentials. Every secret below goes into the provider's environment settings.

## 1. Code on GitHub

Railway and Vercel deploy from a GitHub repository. The owner creates a **private** repository on their account and
pushes `main` (AGENTS.md rule 1 is lifted only for this, on the owner's explicit go-ahead).

## 2. Railway project

1. New project → **Postgres** (Singapore). Note `PGHOST`, `PGPORT`, `PGUSER` (superuser), `PGPASSWORD`.
2. **Bucket** (or Cloudflare R2): note endpoint, bucket name, access key id and secret.
3. Service **api** from the repo, root directory `backend`, Dockerfile build, `LK_PROCESS=api`, `LK_MIGRATE_ON_START=1`, public domain on.
4. Service **worker** from the same repo and root, `LK_PROCESS=worker`, no public domain.

Shared variables for both services (Railway "shared variables"):

| Variable | Value |
|---|---|
| `LK_ENV` | `production` |
| `LK_PG_HOST` / `LK_PG_PORT` | the Postgres private host and port (`${{Postgres.PGHOST}}`, `${{Postgres.PGPORT}}`) |
| `LK_PG_SUPERUSER` / `LK_PG_SUPERUSER_PASSWORD` | `${{Postgres.PGUSER}}` / `${{Postgres.PGPASSWORD}}` (only for the one-time role setup) |
| `LK_DB_NAME` | `lamikraft` |
| `LK_DB_OWNER_USER` / `LK_DB_OWNER_PASSWORD` | `lk_owner` / a new long random password |
| `LK_DB_APP_USER` / `LK_DB_APP_PASSWORD` | `lk_app` / a new long random password (RLS applies to this role) |
| `LK_PUBLIC_ORIGIN` | `https://<project>.vercel.app` (exactly the address people open) |
| `LK_TRUSTED_PROXY_HOPS` | `2` (Vercel, then Railway's edge) |
| `LK_SECRET_KEY` | 64 random bytes, base64 |
| `LK_DATA_ENCRYPTION_KEYS` | as `.env.example` describes (key id and 32-byte key) |
| `LK_STORAGE_BACKEND` | `s3` |
| `LK_S3_ENDPOINT_URL`, `LK_S3_BUCKET`, `LK_S3_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | from the bucket |
| `LK_AI_MODE`, `LK_WHATSAPP_MODE`, `LK_EMAIL_MODE` | `demo` until the owner places live keys |
| `LK_AMAZON_LWA_CLIENT_ID`, `LK_AMAZON_LWA_CLIENT_SECRET`, `LK_AMAZON_REFRESH_TOKEN`, `LK_AMAZON_SELLER_ID` | only after Amazon approves the developer profile; then switch the Amazon channel to Live in Sales › Marketplaces |
| `LK_FLIPKART_APP_ID`, `LK_FLIPKART_APP_SECRET`, `LK_FLIPKART_LOCATION_ID` (optional `LK_FLIPKART_ENDPOINT`) | when the commerce team hands over the Flipkart Seller API access; see `marketplace-live.md` for both platforms |

## 3. One-time database setup (Railway shell on the api service)

```sh
python -m app.cli db ensure-roles     # creates lk_owner and lk_app (needs the superuser variables)
python -m app.cli db create           # the lamikraft database with the extensions
python -m app.cli db migrate          # also runs on every api start
python -m app.cli admin create-first --email <owner email> --name "<owner name>" \
  --company-key lamikraft --company-name "<legal name>" --display-company-name "Lamikraft"
```

The password is typed at the prompt (never on the command line). Afterwards remove `LK_PG_SUPERUSER_PASSWORD` from
the services.

## 4. Vercel project

1. Import the GitHub repository; **Root Directory** `apps/one`; keep "Include files outside the root directory" on
   (the app imports `apps/web/src`). `apps/one/vercel.json` installs at the repository root and builds in Mumbai.
2. Environment variables (Production): `LK_API_INTERNAL_URL=https://<api service>.up.railway.app` and
   `LK_PUBLIC_ORIGIN=https://<project>.vercel.app`. Both are read **at build time**; redeploy after changing them.

## 5. First sign-in and data

1. Open `https://<project>.vercel.app`, sign in as the first administrator, set up MFA.
2. Settings › Company: legal name, address, GSTIN, bank accounts (documents print placeholders until then).
3. Settings › People: invite the team (Sahil, Priya, Priyanka Khanna, Akshay Khanna, Priyanka Chatterjee, Priyanka Roy
   Rudra, Anirudh, Francis …); copy each invite link (email stays Demo until SMTP is configured).
4. Leads: `python -m app.cli import leads <file> --as <admin email> --owner "Priyanka Khanna=<email>" ...` first
   without `--apply` (dry run), then with `--apply`. Upload the sheet to the api service shell temporarily and delete it
   afterwards.
5. Warehouses (Operations › Stock): add the NL and US warehouses with market Export; then opening stock per product.

## 6. Custom domain later

Add the domain in Vercel, point the DNS record as Vercel shows, then change `LK_PUBLIC_ORIGIN` on Railway and Vercel
to the new address and redeploy both.

## 7. Backups

Railway Postgres has daily snapshots on paid plans; keep `lk backup create` (docs/runbooks/backup-restore.md) for an
off-platform copy to the bucket.
