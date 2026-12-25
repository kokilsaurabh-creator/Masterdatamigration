# Expound Master Data Hub

Prepares SAP S/4HANA Migration Cockpit XML files for **Material**, **Customer** and **Vendor** master data. You map each SAP field, load a rules table, upload your source data, and download a ready-to-import XML payload.

## How it fits together

```
web/        React app (Vite + TypeScript)      → static files on Vercel
api/        Vercel Python function entry       → serves /api/*
server/     FastAPI routes, auth, Supabase access
core/       Migration engine (no web/DB code): masters.py, engine.py
templates/  SAP field schemas (*.json) and XML templates
db/         SQL migrations for Supabase
tests/      Engine parity tests + API tests
```

The browser only ever talks to `/api`. Only the server holds the Supabase service key.

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate
```
```bash
pip install -r requirements-dev.txt
```
```bash
MDH_DEMO=1 uvicorn server.main:app --port 8000
```
Then in a second terminal:
```bash
cd web && npm install && npm run dev
```

Open http://localhost:5173. `MDH_DEMO=1` uses in-memory sample data, with sign-ins `admin` / `Admin1234` and `analyst` / `Analyst123`. To use your real database instead, drop `MDH_DEMO` and set the variables from `.env.example`.

API docs are served at http://localhost:8000/api/docs.

## Tests

```bash
python -m pytest tests -q
```

`tests/test_engine_parity.py` runs the **original** pre-revamp XML code (copied verbatim from the backup commit into `tests/legacy/`) and the new engine on 36 generated projects, and requires byte-identical XML. Any change to migration output fails this test unless it is an intentional, documented fix.

## Deploy (Vercel)

1. Run `db/migrations/001_revamp.sql` in Supabase > SQL Editor (once).
2. In Vercel > Project > Settings > Environment Variables, set `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` and `JWT_SECRET` (see `.env.example`).
3. Deploy. `vercel.json` builds `web/` and serves `api/index.py` for `/api/*`.
4. Once the new app works, run `db/migrations/002_enable_rls.sql` to lock the tables to the server.

Existing passwords keep working. Each one is upgraded from SHA-256 to bcrypt automatically on the user's next sign-in.

Vercel limits each upload and each response to about 4.5 MB, which is enough for typical source files and payloads.

## Adding a master data type

1. Add `templates/<name>_fields.json` and its XML template.
2. Register it in `core/masters.py` (`SCHEMA_FILES`, `MASTER_CONFIGS`, `MASTER_TYPES`).
3. Add it to `MASTERS` in `web/src/lib/api.ts`.

The old Streamlit app was removed. It's preserved on branch `backup/pre-revamp-2026-12-25`.
