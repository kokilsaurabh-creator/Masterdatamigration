# Expound Master Data Hub: Revamp Plan

**Backup:** the code as it stood before any revamp work is on branch `backup/pre-revamp-2026-12-25` (commit `935a151`). To roll back, reset to that branch.

**Ground rule:** the migration logic must produce the same output as it does today. That means field mapping, rules matching, wildcard expansion, the Reconciliation Account lookup, the Output Tax slash split, deduplication and XML injection. Phase 0 adds tests that compare XML output before and after every change, so a refactor can't change results without being caught.

---

## Status (updated 2026-12-25)

**Decisions:** A2, a React frontend plus a Python API, both on Vercel. B1, internal linkage only, with no direct SAP push for now. C1, the Execution page is removed.

| Phase | Status |
|---|---|
| 0. Safety net | Done. Backup branch, pinned dependencies, parity tests against the original code, CI workflow |
| 1. Extract the engine | Done. `core/masters.py` and `core/engine.py`, byte-identical output on 36 generated projects |
| 2. Linkage and API | Done. FastAPI in `server/`, DB migration `001_revamp.sql` (tested on Postgres 16 with rollback) |
| 3. Security | Done. bcrypt with silent upgrade, lockout, server-side permissions, audit log, change password, RLS script `002` |
| 4. UI and UX | Done. React app in `web/`, tested end to end in a browser, light and dark themes, phone layout |
| 5. Deployment | Config ready (`vercel.json`). **Not yet deployed**: needs the migration run and env vars set |
| Extras | Done. Rule and run history, copy/export mappings, quality report, session invalidation (see below) |

### Found during the work
- **Five SAP structures are shared between masters, not two.** Customer and Vendor share `S_CUST_GEN`, `S_CUST_COMPANY`, `S_TAX_NUMBERS` and `S_WITHHOLDING_TAX_DATA`. **Customer and Material share `S_MLAN`** (Tax Classification). The migration copies each shared row to every master that uses it, then keeps them separate.
- **A second Customer sheet was silently dropped:** "Contact Internat. Addr. Vers.", from the same `". "` split bug as Additional Addresses. Both are fixed and covered by regression tests.
- **Leading zeros were lost. Fixed.** Uploaded Excel files are now read with every cell as text, so `00`, `0100` and `0000012345` reach the XML unchanged. Rules uploaded before the fix store those values as numbers. The app flags this on the Rules and Generate pages and asks you to upload the rules file again.
- **Wildcard expansion order wasn't fixed. Fixed.** Expanded rows now follow rule order, so the same input always gives the same file. `" * "` with spaces now counts as a wildcard, and characters XML can't hold are removed.
- 2.2 item 6, fields with the same description, turned out to be **by design**. XML columns are keyed by description, so those fields would carry the same value anyway.

### Also built (beyond the original plan)
Rule-set version history with restore. A history of generated XML files, downloadable again. Copy mappings from another project. Mapping-spec export to Excel. Per-master progress on the Projects page. A data-quality check on generated files (blank mandatory fields, values too long for SAP). Changing or resetting a password signs out other sessions. Upload size limit, gzip and security headers. The Streamlit app is retired (still on the backup branch).

All decisions are listed in [`DECISIONS.md`](DECISIONS.md).

### Still to do (your side)
1. Run `db/migrations/001_revamp.sql` in Supabase, set the Vercel env vars, and deploy this branch.
2. Upload each project's rules file again (leading-zero fix).
3. Once the new app works, run `db/migrations/002_enable_rls.sql`.

---

## 1. What the app is today

| Area | File | Lines | State |
|---|---|---|---|
| Routing | `app.py` | 48 | A step number in session state (0 = login, 1 = projects, 2 = dashboard, 3 = execution, 4 = admin). Every module is re-imported on every click. |
| Login | `ui/login.py` | 55 | Checks the user against the Supabase `app_users` table using an unsalted SHA-256 hash. |
| Project picker | `ui/project_setup.py` | 154 | Opens or creates a project. |
| **Dashboard** | `ui/dashboard.py` | 914 | Field Mapping, Rules Definition and XML Generation. **All of the real migration logic lives here, mixed in with the UI code.** |
| Execution | `ui/execution.py` | 110 | A second "pipeline" page. **No button leads to it, so it can't be reached.** |
| Core engine | `core/mapper.py`, `rules_engine.py`, `input_handler.py` | ~110 | **Not connected to anything (see 2.1).** |
| Admin | `ui/admin.py` | 299 | Users, permissions, and Plant to Storage Location upload. |
| Styling | `ui/styles.py` + inline HTML | 230+ | Colours and spacing are hard-coded, with about 40 inline `style=` strings. |

## 2. Problems found

### 2.1 Broken linkage between modules (the "API linkage" problem)
1. **The `core/` engine and the Execution page are disconnected.** `core/mapper.py`, `core/rules_engine.py` and `core/input_handler.py` look for mapping types named `"Direct"`, `"Fixed"` and `"Input"`. The dashboard saves different names: `"Fixed Values"`, `"Based on Fixed Rules"`, `"Based on User Input"` and `"Keep Blank"`. So those modules never find any rows. Nothing navigates to step 3 either, so `ui/execution.py` is dead code.
2. **`core/db.py` duplicates the dashboard's helpers.** `save_mapping_to_db` and `get_view_saved_mappings` there are never used. The dashboard has its own copies that talk to Supabase directly.
3. **There is no service or API layer.** Every screen calls `supabase.table(...)` itself, about 30 calls spread over 4 files. Nothing outside Streamlit, such as a web frontend, a scheduled job or an SAP push, can reuse the logic.
4. **Deployment mismatch.** This repo is a Streamlit app, which needs a long-running Python server. Vercel can't run that. Whatever is live at `sapmigrationcockpit.vercel.app` is either a different codebase or a wrapper around this one. This has to be confirmed before deciding how the frontend links to the backend (see Decision A).

### 2.2 Bugs that affect data
1. **Customer and Vendor mappings overwrite each other.** Both masters map "General Data" to `("1. General Data", "S_CUST_GEN")` and "Company Data" to `("2. Company Data", "S_CUST_COMPANY")` in `LEGACY_VIEW_MAP`. Saving uses `on_conflict = project_name, sap_structure, field_name`. If one project has both Vendor and Customer, saving a Vendor field silently overwrites the Customer field with the same name, and the reverse. The `field_mappings` table has no `master_type` column to keep them apart.
2. **Customer "Additional Addresses" never reaches the XML.** Its view name is `"1.1 Additional Addresses"`. XML generation gets the sheet name by splitting on `". "`, and that string doesn't contain `". "`. The sheet name never matches the template, so the rows are dropped.
3. **Vendor "Withholding Tax" name mismatch.** The map key is `"Withholding Tax"` but the schema sheet is `"Withholding Tax Data"`. It falls back to a generated name, which works but differs from the other views.
4. **Saving rules isn't atomic.** The code deletes all existing rules and then inserts the new ones in batches. If an insert fails halfway, the project is left with some or none of its rules.
5. **Opening a project as Admin.** The code calls `.single()` on `migration_projects`. If a project has more than one master row, that raises an error, and the bare `except:` silently falls back to Material Master.
6. **Fields with the same description are hidden.** The mapping grid skips any field whose description has already appeared, and mappings are stored by description, not by SAP field code. Two different SAP fields with the same label can't both be mapped.

### 2.3 Security
1. Passwords use **unsalted SHA-256**. They should move to bcrypt or argon2, with existing users upgraded automatically on their next login.
2. **Permissions are only checked in the UI.** The Supabase key in `secrets.toml` can read and write every table. Row Level Security policies are needed so a user can only reach their own projects.
3. **HTML injection.** Usernames and project names go into `unsafe_allow_html` markup without escaping. A project named `<img onerror=...>` would run script.
4. There's no session timeout, no audit log of who changed which mapping or rule, and no lockout after repeated wrong passwords. The `is_locked` flag can only be set by hand.

### 2.4 Code health
- `ui/dashboard.py` is 914 lines in one function, and the XML engine is a 330-line block inside a button handler.
- Each rerun reloads every module with `importlib.reload`, which is slow.
- Broad `except Exception: pass` blocks hide errors.
- `requirements.txt` has no version pins and doesn't list `streamlit` itself.
- Repository clutter: `test.txt`, `dashboard code backup for material.txt`, `customer_fields.json.bak`, and three empty CSVs in `configs/`.
- There are no tests.

### 2.5 UI and UX
- Each page repeats the same header and logout code with its own column widths, so the header is laid out differently on every page.
- There's no step indicator showing Map, then Rules, then Generate, and no completeness signal such as "37 of 52 mandatory fields mapped".
- Mapping saves one SAP view at a time with no unsaved-changes warning, so switching views loses edits.
- Errors are raw Python exceptions, and warnings are written one per record, which floods the screen on large files.
- XML generation gives no summary or validation report. It doesn't say how many rows each sheet got, which records were skipped and why, or which mandatory fields are blank.
- Uploads don't check columns against the template before processing.
- Fixed pixel layouts break on smaller laptops, and there's no dark mode.
- There's no project overview showing status per master, last edit, or who edited.

---

## 3. Plan by phase

### Phase 0: Safety net (do first)
- [x] Back up the code to `backup/pre-revamp-2026-12-25`.
- [ ] Pin dependency versions and add `streamlit` to `requirements.txt`.
- [ ] **Golden-output tests:** build sample source and rules files for Material, Customer and Vendor, run the current XML engine on them, and save the resulting XML as reference files. Every later change must reproduce those files exactly, except where a bug fix below changes them on purpose. Those differences get reviewed one by one.
- [ ] Add a CI workflow that runs the tests on every push.

### Phase 1: Extract the engine (logic unchanged)
Create a `core/` package with no Streamlit code in it:
- `core/schema.py`: loads the JSON schemas, the view map and the per-master config (base columns, rule keys, primary key, template file). This replaces the `if/elif` chain in the dashboard.
- `core/repository.py`: the only module that calls Supabase. It covers users, projects, permissions, mappings, rules and storage locations.
- `core/engine/expand.py`: wildcard expansion for Plant, Distribution Channel, Division and Storage Location.
- `core/engine/resolve.py`: rule matching and value resolution, including the Reconciliation Account lookup.
- `core/engine/postprocess.py`: the Output Tax slash split and deduplication.
- `core/engine/xml_writer.py`: XML template injection.
- `core/engine/pipeline.py`: one call, `generate_payload(project, master, source_df) -> (xml, report)`.
- Delete or rewrite `core/mapper.py`, `core/rules_engine.py`, `core/input_handler.py` and `ui/execution.py`, which are dead (Decision C).

The code moves as-is. The golden tests must pass after every move.

### Phase 2: Fix the linkage and API layer
- Add a **FastAPI service** (`api/`) on top of `core/`, with endpoints for auth, projects, permissions, mappings, rules, storage locations and generating XML. It uses JWT sessions and generates OpenAPI docs automatically.
- Streamlit (or the new frontend, per Decision A) calls `core/` or the API instead of Supabase directly.
- Fix the bugs in 2.2:
  - Add a `master_type` column to `field_mappings`, change the unique key to `(project_name, master_type, sap_structure, field_name)`, and backfill existing rows.
  - Store the SAP field code alongside the description.
  - Get the sheet name from the schema instead of splitting the string.
  - Make rule saves atomic with a Supabase RPC transaction, or stage new rules and swap them in.
- Supply a SQL migration script for all schema changes, with a rollback script.

### Phase 3: Security hardening
- Switch to bcrypt and upgrade existing hashes on each user's next successful login, so nobody has to reset.
- Add Supabase Row Level Security policies. The app uses a scoped key and the service key stays server-side only.
- Escape every user value written into HTML.
- Lock an account after 5 failed logins, add an idle session timeout, and add an audit log table recording who changed what and when.
- Add "Change my password" to the user menu, so admins don't have to reset passwords in SQL.

### Phase 4: UI and UX revamp
- **Design system:** one theme file with colour, spacing and type tokens, light and dark modes, and shared components (app header, page title, status badge, empty state, stat card).
- **Navigation:** a persistent sidebar or top bar with the project switcher, master switcher, user menu and admin link. The project, master and step appear in the URL so browser back and refresh work.
- **Project home:** one card per master showing mapping completeness %, rules loaded, last XML run, and last edited by.
- **Field Mapping:** a left list of SAP views with completeness badges, filters for mandatory-unmapped and search, bulk actions (set all of a view to Keep Blank), an unsaved-changes guard, and copying mappings from another project.
- **Rules:** column validation before saving, a diff against the current rules (added, changed, removed), and versioned rule sets you can roll back.
- **XML Generation:** a stepper (Upload, Validate, Generate, Download), a pre-flight report of missing mandatory values and unmatched rules, a grouped warnings table instead of one message per record, and a run history with downloads of past payloads.
- **Admin:** a user table with inline actions (reset, lock, role), a permission matrix of users by projects and masters, and an audit log viewer.
- Responsive layout, accessible contrast, keyboard focus states, and loading skeletons.

### Phase 5: Deployment and operations
- Host the backend somewhere that runs long-lived Python, such as Streamlit Community Cloud, Render, Railway or Azure App Service. If Decision A picks React, put the frontend on Vercel.
- Configure all secrets through environment variables, add a health-check endpoint, structured logging and error tracking.
- Write a README covering setup, configuration, the database schema and how to add a new master type.

---

## 4. Decisions needed before starting

**A. Frontend stack**
- **A1 (recommended): keep Streamlit, restructured.** It's the fastest route, the least risky, and any Python developer can maintain it. The API layer from Phase 2 is still built so other clients can reuse it.
- **A2: FastAPI backend and a React frontend on Vercel.** This gives the most polished UX, fits the `vercel.app` domain, and allows true multi-page routing. It's roughly three times the effort, and the team then has two codebases to maintain.

**B. What "API linkage" should cover**
- B1: internal linkage only. Fix the disconnected engine and add the service and API layer above. This is in the plan.
- B2: also push data straight to SAP S/4HANA, using the Migration Cockpit staging tables or OData APIs, instead of downloading XML. That needs SAP system access details and is a separate phase.

**C. The Execution page (`ui/execution.py`)**
- C1 (recommended): remove it. XML Generation already does the job properly.
- C2: rebuild it as a quick Excel export using the new engine.

## 5. Order of work and checkpoints
1. Phase 0, then Phase 1, with tests passing at every commit. Output is identical, and this is a safe point to demo.
2. Phase 2, plus the database migration script. You run the migration in Supabase.
3. Phase 3. Existing users keep their passwords, which upgrade silently on next login.
4. Phase 4, one screen at a time, each demoable on its own.
5. Phase 5.

All work happens on `claude/jolly-ritchie-8qyu54`, and `main` changes only when you merge.
