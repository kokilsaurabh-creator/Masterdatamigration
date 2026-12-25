"""All database access goes through this module.

SupabaseRepository talks to the real database. MemoryRepository has the
same methods and is used by the tests (and for local demos without Supabase).
Table and column names match the existing Supabase tables, plus the columns
added by db/migrations/001_revamp.sql.
"""
from __future__ import annotations

import itertools
from datetime import datetime, timezone
from typing import Any, Protocol

PAGE = 1000
SNAPSHOTS_KEPT = 10   # previous rule sets kept per project/master (same in SQL)
RUNS_KEPT = 20        # generated payloads kept per project/master (same in SQL)


class Repository(Protocol):
    # users
    def get_user_by_username(self, username: str) -> dict | None: ...
    def get_user(self, user_id: Any) -> dict | None: ...
    def list_users(self) -> list[dict]: ...
    def create_user(self, row: dict) -> dict: ...
    def update_user(self, user_id: Any, fields: dict) -> None: ...
    # projects and permissions
    def list_projects(self) -> list[dict]: ...
    def create_project(self, project_name: str, master_type: str) -> None: ...
    def list_permissions(self, user_id: Any | None = None) -> list[dict]: ...
    def add_permission(self, user_id: Any, project_name: str, master_type: str) -> None: ...
    def delete_permission(self, permission_id: Any) -> None: ...
    # mappings and rules
    def list_mappings(self, project: str, master: str) -> list[dict]: ...
    def upsert_mappings(self, rows: list[dict]) -> None: ...
    def list_rules(self, project: str, master: str) -> list[dict]: ...
    def replace_rules(self, project: str, master: str, rules: list[dict], username: str | None = None) -> None: ...
    def list_rule_snapshots(self, project: str, master: str) -> list[dict]: ...
    def get_rule_snapshot(self, snapshot_id: Any) -> dict | None: ...
    # generation runs
    def add_run(self, run: dict) -> Any: ...
    def list_runs(self, project: str, master: str) -> list[dict]: ...
    def get_run(self, run_id: Any) -> dict | None: ...
    # storage locations
    def list_storage_locations(self, project: str) -> list[dict]: ...
    def add_storage_locations(self, rows: list[dict]) -> None: ...
    # audit
    def add_audit(self, entry: dict) -> None: ...
    def list_audit(self, limit: int = 200) -> list[dict]: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SupabaseRepository:
    def __init__(self, url: str, key: str):
        from supabase import create_client  # imported lazily so tests don't need it
        self.db = create_client(url, key)

    def _t(self, name: str):
        return self.db.table(name)

    def _all(self, query) -> list[dict]:
        rows, start = [], 0
        while True:
            res = query.range(start, start + PAGE - 1).execute()
            rows.extend(res.data or [])
            if not res.data or len(res.data) < PAGE:
                return rows
            start += PAGE

    # users
    def get_user_by_username(self, username):
        res = self._t("app_users").select("*").eq("username", username).limit(1).execute()
        return res.data[0] if res.data else None

    def get_user(self, user_id):
        res = self._t("app_users").select("*").eq("id", user_id).limit(1).execute()
        return res.data[0] if res.data else None

    def list_users(self):
        return self._t("app_users").select("id, username, role, is_locked, failed_attempts, created_at") \
            .order("username").execute().data or []

    def create_user(self, row):
        return self._t("app_users").insert(row).execute().data[0]

    def update_user(self, user_id, fields):
        self._t("app_users").update(fields).eq("id", user_id).execute()

    # projects and permissions
    def list_projects(self):
        return self._all(self._t("migration_projects").select("project_name, master_type"))

    def create_project(self, project_name, master_type):
        self._t("migration_projects").insert({"project_name": project_name, "master_type": master_type}).execute()

    def list_permissions(self, user_id=None):
        q = self._t("user_permissions").select("id, user_id, project_name, master_type")
        if user_id is not None:
            q = q.eq("user_id", user_id)
        return self._all(q)

    def add_permission(self, user_id, project_name, master_type):
        self._t("user_permissions").upsert(
            {"user_id": user_id, "project_name": project_name, "master_type": master_type},
            on_conflict="user_id,project_name,master_type").execute()

    def delete_permission(self, permission_id):
        self._t("user_permissions").delete().eq("id", permission_id).execute()

    # mappings and rules
    def list_mappings(self, project, master):
        return self._all(self._t("field_mappings").select("*").eq("project_name", project).eq("master_type", master))

    def upsert_mappings(self, rows):
        if rows:
            self._t("field_mappings").upsert(
                rows, on_conflict="project_name,master_type,sap_structure,field_name").execute()

    def list_rules(self, project, master):
        rows = self._all(self._t("project_fixed_rules").select("id, rule_data")
                         .eq("project_name", project).eq("master_type", master).order("id"))
        return [r["rule_data"] for r in rows]

    def replace_rules(self, project, master, rules, username=None):
        # One transaction in Postgres: the current rules are snapshotted, then
        # replaced. Either all new rules are saved or none.
        self.db.rpc("replace_project_rules", {"p_project": project, "p_master": master,
                                              "p_rules": rules, "p_username": username}).execute()

    def list_rule_snapshots(self, project, master):
        return self._t("rule_snapshots").select("id, at, username, row_count") \
            .eq("project_name", project).eq("master_type", master).order("id", desc=True).execute().data or []

    def get_rule_snapshot(self, snapshot_id):
        res = self._t("rule_snapshots").select("*").eq("id", snapshot_id).limit(1).execute()
        return res.data[0] if res.data else None

    def add_run(self, run):
        res = self.db.rpc("add_generation_run", {"p_run": run}).execute()
        return res.data

    def list_runs(self, project, master):
        return self._t("generation_runs").select(
            "id, at, username, filename, source_records, total_rows, warnings") \
            .eq("project_name", project).eq("master_type", master).order("id", desc=True).execute().data or []

    def get_run(self, run_id):
        res = self._t("generation_runs").select("*").eq("id", run_id).limit(1).execute()
        return res.data[0] if res.data else None

    # storage locations
    def list_storage_locations(self, project):
        return self._all(self._t("PlantStorageLocationMapping")
                         .select("plant_code, storage_location_code, created_at").eq("project_name", project))

    def add_storage_locations(self, rows):
        for i in range(0, len(rows), 500):
            self._t("PlantStorageLocationMapping").insert(rows[i:i + 500]).execute()

    # audit
    def add_audit(self, entry):
        self._t("audit_log").insert(entry).execute()

    def list_audit(self, limit=200):
        return self._t("audit_log").select("*").order("at", desc=True).limit(limit).execute().data or []


class MemoryRepository:
    """In-memory stand-in with the same behaviour, for tests and offline demos."""

    def __init__(self):
        self.users: list[dict] = []
        self.projects: list[dict] = []
        self.permissions: list[dict] = []
        self.mappings: list[dict] = []
        self.rules: dict[tuple[str, str], list[dict]] = {}
        self.slocs: list[dict] = []
        self.audit: list[dict] = []
        self.snapshots: list[dict] = []
        self.runs: list[dict] = []
        self._ids = itertools.count(1)

    def get_user_by_username(self, username):
        return next((dict(u) for u in self.users if u["username"] == username), None)

    def get_user(self, user_id):
        return next((dict(u) for u in self.users if str(u["id"]) == str(user_id)), None)

    def list_users(self):
        return sorted(({k: v for k, v in u.items() if k != "password_hash"} for u in self.users),
                      key=lambda u: u["username"])

    def create_user(self, row):
        if self.get_user_by_username(row["username"]):
            raise ValueError("duplicate key value violates unique constraint")
        u = {"id": next(self._ids), "is_locked": False, "failed_attempts": 0, "created_at": _now(), **row}
        self.users.append(u)
        return dict(u)

    def update_user(self, user_id, fields):
        for u in self.users:
            if str(u["id"]) == str(user_id):
                u.update(fields)

    def list_projects(self):
        return [dict(p) for p in self.projects]

    def create_project(self, project_name, master_type):
        self.projects.append({"project_name": project_name, "master_type": master_type})

    def list_permissions(self, user_id=None):
        return [dict(p) for p in self.permissions if user_id is None or str(p["user_id"]) == str(user_id)]

    def add_permission(self, user_id, project_name, master_type):
        if not any(str(p["user_id"]) == str(user_id) and p["project_name"] == project_name
                   and p["master_type"] == master_type for p in self.permissions):
            self.permissions.append({"id": next(self._ids), "user_id": user_id,
                                     "project_name": project_name, "master_type": master_type})

    def delete_permission(self, permission_id):
        self.permissions = [p for p in self.permissions if str(p["id"]) != str(permission_id)]

    def list_mappings(self, project, master):
        return [dict(m) for m in self.mappings if m["project_name"] == project and m["master_type"] == master]

    def upsert_mappings(self, rows):
        for row in rows:
            key = (row["project_name"], row["master_type"], row["sap_structure"], row["field_name"])
            for m in self.mappings:
                if (m["project_name"], m["master_type"], m["sap_structure"], m["field_name"]) == key:
                    m.update(row)
                    break
            else:
                self.mappings.append(dict(row))

    def list_rules(self, project, master):
        return [dict(r) for r in self.rules.get((project, master), [])]

    def replace_rules(self, project, master, rules, username=None):
        current = self.rules.get((project, master), [])
        if current:
            self.snapshots.append({"id": next(self._ids), "at": _now(), "username": username, "project_name": project,
                                   "master_type": master, "row_count": len(current), "rules": [dict(r) for r in current]})
            keep = [x for x in self.snapshots if (x["project_name"], x["master_type"]) == (project, master)][-SNAPSHOTS_KEPT:]
            self.snapshots = [x for x in self.snapshots if (x["project_name"], x["master_type"]) != (project, master)] + keep
        self.rules[(project, master)] = [dict(r) for r in rules]

    def list_rule_snapshots(self, project, master):
        return [{k: x[k] for k in ("id", "at", "username", "row_count")} for x in reversed(self.snapshots)
                if (x["project_name"], x["master_type"]) == (project, master)]

    def get_rule_snapshot(self, snapshot_id):
        return next((dict(x) for x in self.snapshots if str(x["id"]) == str(snapshot_id)), None)

    def add_run(self, run):
        row = {"id": next(self._ids), "at": _now(), **run}
        self.runs.append(row)
        key = (run["project_name"], run["master_type"])
        keep = [r for r in self.runs if (r["project_name"], r["master_type"]) == key][-RUNS_KEPT:]
        self.runs = [r for r in self.runs if (r["project_name"], r["master_type"]) != key] + keep
        return row["id"]

    def list_runs(self, project, master):
        cols = ("id", "at", "username", "filename", "source_records", "total_rows", "warnings")
        return [{k: r.get(k) for k in cols} for r in reversed(self.runs)
                if (r["project_name"], r["master_type"]) == (project, master)]

    def get_run(self, run_id):
        return next((dict(r) for r in self.runs if str(r["id"]) == str(run_id)), None)

    def list_storage_locations(self, project):
        return [dict(s) for s in self.slocs if s["project_name"] == project]

    def add_storage_locations(self, rows):
        self.slocs.extend({"created_at": _now(), **r} for r in rows)

    def add_audit(self, entry):
        self.audit.append({"id": next(self._ids), "at": _now(), **entry})

    def list_audit(self, limit=200):
        return list(reversed(self.audit))[:limit]
