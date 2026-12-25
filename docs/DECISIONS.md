# Decisions taken during the revamp

You asked for the revamp to go ahead without waiting for approvals. These are the decisions I made along the way and why. Anything here can be reversed. The original code is on branch `backup/pre-revamp-2026-12-25`.

## Architecture
1. **React + TypeScript frontend and a Python (FastAPI) API, both on Vercel.** You agreed to React on Vercel. The API is one Vercel Python function (`api/index.py`), so there is still a single deployment and a single URL.
2. **The migration logic was moved, not rewritten.** `core/engine.py` is a line-by-line port of the logic in the old `ui/dashboard.py`. Tests compare its XML byte for byte against the original code on 36 generated projects, so a refactor can't silently change results.
3. **The browser never talks to Supabase directly.** All reads and writes go through the API with the service key, which stays on the server. This is what makes server-side permission checks and the RLS lock-down possible.
4. **The Streamlit app was retired**, along with the unreachable Execution page and the unconnected `core/mapper.py`, `rules_engine.py` and `input_handler.py`. All of it is still on the backup branch.
5. **Demo mode** (`MDH_DEMO=1`) runs the whole app on in-memory data, with no Supabase needed, for local trials and tests.

## Bugs fixed (these change output, deliberately)
6. **Mappings no longer overwrite each other between masters.** Five SAP structures are shared: Customer and Vendor share four, and Customer and Material share `S_MLAN`. Saving one master used to overwrite the other's mapping. Mappings are now stored per master, and the migration copies existing rows to every master that uses the structure.
7. **Two Customer sheets were silently dropped and are now generated:** "1.1 Additional Addresses" and "Contact Internat. Addr. Vers.". They were lost to a name-splitting bug.
8. **Leading zeros are kept.** Excel uploads are read as text, so `00` and `0100` stay as they are. Rules saved before the fix are flagged with a request to upload them again.
9. **Repeatable output.** Wildcard-expanded rows follow rule order, so the same input always gives the same file. Before, the order could change between runs.
10. **`" * "` with spaces counts as a wildcard.**
11. **Characters XML can't contain** (control characters pasted from other systems) are removed, so SAP doesn't reject the file.
12. **Saving rules is atomic.** It is one database transaction, so a failure can no longer leave a project with half its rules or none.

## Security
13. **Passwords use bcrypt.** Existing SHA-256 passwords still work and are upgraded silently at the next login, so nobody has to reset.
14. **An account locks after 5 wrong passwords.** An admin can unlock it.
15. **Permissions are enforced by the API**, not only hidden in the UI.
16. **Sessions:** 8-hour tokens and a 60-minute idle sign-out. Changing or resetting a password signs out every other session.
17. **New passwords** need at least 8 characters, with letters and digits. Existing passwords aren't forced to change.
18. **An audit log** records logins, saves, generations and admin actions, and is viewable under Admin, Activity.
19. **Hardening:** a 4 MB upload limit (`MAX_UPLOAD_MB`), safe project names, security headers, no caching of API responses, and generic error messages without stack traces.
20. **RLS script (`002`)**, to run once the new app works. It blocks the public anon key from reading the tables.

## Features added
21. **Rules version history:** the last 10 rule sets per project and master, restorable in one click.
22. **Generation history:** the last 20 XML files per project and master, stored compressed and downloadable again, with their reports.
23. **Data-quality check** on every generated file: mandatory fields left blank, and values longer than SAP allows (Material, where the schema has lengths).
24. **Copy mappings from another project.** You need access to both projects.
25. **Mapping-spec export** to Excel, for review and sign-off.
26. **Progress per master** on the Projects page: % of mandatory fields mapped, rule count, and the date of the last XML.
27. **Rules are saved by re-sending the file**, not a large JSON body, and the template's columns are checked on the server.

## UI and UX
28. A three-step workspace (Mapping, then Rules, then Generate XML) with an Overview checklist. Mapping shows mandatory-field progress per view, and Generate gives warnings and quality checks before you download.
29. A consistent design system with light and dark themes, a layout that works on a phone, keyboard-accessible controls, and toasts instead of page reloads.
30. Clear warnings instead of silent blanks: incomplete mapping, missing rules, missing template columns, and records skipped during wildcard expansion.

## Not done, on purpose
- **No direct push to SAP.** The output stays an XML file for the Migration Cockpit, as agreed.
- **The old SHA-256 hashes aren't force-reset.** They upgrade on login.
- **Duplicate field descriptions** within a view were left as they are. XML columns are keyed by description, so this is by design.
