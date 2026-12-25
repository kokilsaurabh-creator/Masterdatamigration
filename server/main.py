"""HTTP API for the Expound Master Data Hub. Every route is under /api.

Local run:  uvicorn server.main:app --reload
On Vercel the same app is served by api/index.py.
"""
from __future__ import annotations

import base64
import gzip
import logging
import re
from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import quote

import jwt
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from core import engine
from core.masters import MASTER_TYPES, MAPPING_TYPES, SchemaError, get_master_config, load_schema
from server import workspace as ws
from server.config import settings
from server.repository import Repository
from server.security import (create_token, decode_token, hash_password, is_legacy_hash, password_version,
                             validate_new_password, verify_password)

log = logging.getLogger("mdh")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _default_repo() -> Repository:
    import os
    if os.environ.get("MDH_DEMO") == "1":
        from server.demo import demo_repository
        log.warning("MDH_DEMO=1: using in-memory demo data, not Supabase")
        return demo_repository()
    from server.repository import SupabaseRepository
    if not settings.supabase_url or not settings.supabase_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set.")
    return SupabaseRepository(settings.supabase_url, settings.supabase_key)


def get_repo() -> Repository:
    return _default_repo()


def get_secret() -> str:
    import os
    if not settings.jwt_secret and os.environ.get("MDH_DEMO") == "1":
        return "demo-only-secret-not-for-production-use-0123456789"
    if not settings.jwt_secret:
        raise HTTPException(500, "Server is missing JWT_SECRET.")
    return settings.jwt_secret


Repo = Annotated[Repository, Depends(get_repo)]


def current_user(request: Request, repo: Repo, secret: Annotated[str, Depends(get_secret)]) -> dict:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "Not signed in.")
    try:
        claims = decode_token(header[7:], secret)
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Your session has expired. Please sign in again.")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid session.")
    user = repo.get_user(claims["sub"])
    if not user:
        raise HTTPException(401, "Account no longer exists.")
    if claims.get("pwv") != password_version(user.get("password_hash", "")):
        raise HTTPException(401, "Your password was changed. Please sign in again.")
    if user.get("is_locked"):
        raise HTTPException(403, "Your account is locked. Please contact an Administrator.")
    return user


User = Annotated[dict, Depends(current_user)]


def require_admin(user: User) -> dict:
    if user.get("role") != "Admin":
        raise HTTPException(403, "Administrator access required.")
    return user


Admin = Annotated[dict, Depends(require_admin)]


def _check_master(master: str) -> None:
    if master not in MASTER_TYPES:
        raise HTTPException(404, f"Unknown master type '{master}'.")


def require_access(repo: Repository, user: dict, project: str, master: str) -> None:
    """Server-side permission check (the old app only checked in the UI)."""
    _check_master(master)
    if not any(p["project_name"] == project for p in repo.list_projects()):
        raise HTTPException(404, f"Project '{project}' not found.")
    if user.get("role") == "Admin":
        return
    if not any(p["project_name"] == project and p["master_type"] == master
               for p in repo.list_permissions(user["id"])):
        raise HTTPException(403, f"You do not have access to {project} / {master}.")


def audit(repo: Repository, user: dict | None, action: str, project: str | None = None,
          master: str | None = None, details: dict | None = None) -> None:
    try:
        repo.add_audit({"username": user["username"] if user else None, "action": action,
                        "project_name": project, "master_type": master, "details": details or {}})
    except Exception:  # auditing must never break the request
        log.exception("audit write failed")


def public_user(u: dict) -> dict:
    return {"id": u["id"], "username": u["username"], "role": u.get("role", "User"),
            "is_locked": bool(u.get("is_locked")), "failed_attempts": u.get("failed_attempts") or 0,
            "created_at": u.get("created_at")}


def file_response(data: bytes, filename: str, media_type: str) -> Response:
    return Response(data, media_type=media_type,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})


def slug(s: str) -> str:
    return s.replace(" ", "_")


async def read_upload(file: UploadFile) -> bytes:
    data = await file.read()
    if not data:
        raise HTTPException(400, "The uploaded file is empty.")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"The file is larger than {settings.max_upload_mb:g} MB. Split it into smaller files.")
    return data


async def read_excel(file: UploadFile):
    try:
        return ws.read_excel_upload(await read_upload(file))
    except ws.ValidationError as e:
        raise HTTPException(422, e.errors[0]["message"])


# Letters, digits, spaces, dot, dash, underscore. Keeps names safe in URLs and file names.
PROJECT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,119}$")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
auth = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str


@auth.post("/login")
def login(body: LoginIn, repo: Repo, secret: Annotated[str, Depends(get_secret)]):
    generic = HTTPException(401, "Invalid username or password.")
    user = repo.get_user_by_username(body.username.strip())
    if not user:
        raise generic
    if user.get("is_locked"):
        raise HTTPException(403, "Your account is locked. Please contact an Administrator.")
    if not verify_password(body.password, user.get("password_hash", "")):
        attempts = (user.get("failed_attempts") or 0) + 1
        fields: dict[str, Any] = {"failed_attempts": attempts}
        if attempts >= settings.max_failed_logins:
            fields["is_locked"] = True
        repo.update_user(user["id"], fields)
        audit(repo, user, "login_failed", details={"attempts": attempts, "locked": fields.get("is_locked", False)})
        if fields.get("is_locked"):
            raise HTTPException(403, "Too many failed attempts. Your account is now locked; contact an Administrator.")
        raise generic
    fields = {"failed_attempts": 0}
    if is_legacy_hash(user["password_hash"]):
        fields["password_hash"] = hash_password(body.password)  # silent upgrade to bcrypt
    repo.update_user(user["id"], fields)
    user = {**user, **fields}
    audit(repo, user, "login")
    return {"token": create_token(user, secret, settings.session_minutes), "user": public_user(user),
            "expires_in": settings.session_minutes * 60}


@auth.get("/me")
def me(user: User):
    return public_user(user)


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


@auth.post("/change-password")
def change_password(body: ChangePasswordIn, user: User, repo: Repo, secret: Annotated[str, Depends(get_secret)]):
    if not verify_password(body.current_password, user.get("password_hash", "")):
        raise HTTPException(400, "Current password is incorrect.")
    if err := validate_new_password(body.new_password):
        raise HTTPException(400, err)
    if body.new_password == body.current_password:
        raise HTTPException(400, "The new password must be different from the current one.")
    new_hash = hash_password(body.new_password)
    repo.update_user(user["id"], {"password_hash": new_hash})
    audit(repo, user, "password_changed")
    # Other sessions of this user are signed out; this one gets a fresh token.
    return {"ok": True, "token": create_token({**user, "password_hash": new_hash}, secret, settings.session_minutes)}


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------
projects = APIRouter(prefix="/projects", tags=["projects"])


@projects.get("")
def list_projects(user: User, repo: Repo):
    rows = repo.list_projects()
    if user.get("role") == "Admin":
        names = list(dict.fromkeys(r["project_name"] for r in rows))
        primary = {}
        for r in rows:
            primary.setdefault(r["project_name"], r["master_type"])
        return [{"project_name": n, "primary_master": primary[n], "masters": MASTER_TYPES} for n in names]
    allowed: dict[str, list[str]] = {}
    existing = {r["project_name"] for r in rows}
    for p in repo.list_permissions(user["id"]):
        if p["project_name"] in existing and p["master_type"] not in allowed.setdefault(p["project_name"], []):
            allowed[p["project_name"]].append(p["master_type"])
    return [{"project_name": n, "primary_master": m[0], "masters": [x for x in MASTER_TYPES if x in m]}
            for n, m in allowed.items()]


class ProjectIn(BaseModel):
    project_name: str = Field(min_length=1, max_length=120)
    master_type: str


@projects.post("", status_code=201)
def create_project(body: ProjectIn, admin: Admin, repo: Repo):
    name = body.project_name.strip()
    _check_master(body.master_type)
    if not PROJECT_NAME.match(name):
        raise HTTPException(400, "Use letters, numbers, spaces, '.', '-' or '_' (up to 120 characters), "
                                 "starting with a letter or number.")
    if any(r["project_name"] == name for r in repo.list_projects()):
        raise HTTPException(409, "A project with this name already exists.")
    repo.create_project(name, body.master_type)
    audit(repo, admin, "project_created", name, body.master_type)
    return {"project_name": name, "primary_master": body.master_type, "masters": MASTER_TYPES}


@projects.get("/{project}/progress")
def project_progress(project: str, user: User, repo: Repo):
    """Per-master progress for the projects page (only masters the user can open)."""
    out = []
    for master in MASTER_TYPES:
        try:
            require_access(repo, user, project, master)
        except HTTPException as e:
            if e.status_code == 404:
                raise
            continue
        t = ws.mapping_summary(repo, project, master)["totals"]
        runs = repo.list_runs(project, master)
        out.append({"master": master, "mandatory": t["mandatory"], "mandatory_mapped": t["mandatory_mapped"],
                    "configured": t["configured"], "rules_count": len(repo.list_rules(project, master)),
                    "last_run_at": runs[0]["at"] if runs else None})
    return out


# ---------------------------------------------------------------------------
# Workspace: /projects/{project}/masters/{master}/...
# ---------------------------------------------------------------------------
wsr = APIRouter(prefix="/projects/{project}/masters/{master}", tags=["workspace"])


def access(project: str, master: str, user: User, repo: Repo) -> dict:
    require_access(repo, user, project, master)
    return user


Access = Annotated[dict, Depends(access)]


@wsr.get("/schema")
def get_schema(project: str, master: str, user: Access):
    try:
        return {"views": ws.schema_views(master), "mapping_types": MAPPING_TYPES}
    except SchemaError as e:
        raise HTTPException(500, str(e))


@wsr.get("/summary")
def get_summary(project: str, master: str, user: Access, repo: Repo):
    summary = ws.mapping_summary(repo, project, master)
    rules = repo.list_rules(project, master)
    summary["rules_count"] = len(rules)
    summary["rules_numeric_keys"] = ws.numeric_rule_columns(rules, master)
    summary["rule_fields"] = ws.rule_fields(repo, project, master)
    summary["input_fields"] = ws.input_fields(repo, project, master)
    if master == "Material Master":
        summary["storage_locations"] = len(repo.list_storage_locations(project))
    runs = repo.list_runs(project, master)
    summary["last_run"] = runs[0] if runs else None
    return summary


@wsr.get("/mappings")
def get_mappings(project: str, master: str, user: Access, repo: Repo):
    return [{"view_name": m["view_name"], "field_name": m["field_name"], "mapping_type": m["mapping_type"],
             "fixed_value": m.get("fixed_value"), "is_mandatory": m.get("is_mandatory", False)}
            for m in ws.mappings_for_master(repo, project, master)]


class MappingItem(BaseModel):
    field_name: str
    mapping_type: str = "Blank (Default)"
    fixed_value: str | None = None


class MappingSaveIn(BaseModel):
    view: str
    items: list[MappingItem]


@wsr.put("/mappings")
def save_mappings(project: str, master: str, body: MappingSaveIn, user: Access, repo: Repo):
    try:
        rows = ws.build_mapping_rows(project, master, body.view, [i.model_dump() for i in body.items])
    except ws.ValidationError as e:
        return JSONResponse({"detail": "Some fields need attention.", "errors": e.errors}, status_code=422)
    repo.upsert_mappings(rows)
    audit(repo, user, "mappings_saved", project, master, {"view": body.view, "fields": len(rows)})
    return {"saved": len(rows)}


class CopyIn(BaseModel):
    from_project: str


@wsr.post("/mappings/copy")
def copy_mappings(project: str, master: str, body: CopyIn, user: Access, repo: Repo):
    """Copies every saved mapping of this master from another project (overwriting matching fields)."""
    if body.from_project == project:
        raise HTTPException(400, "Choose a different project to copy from.")
    require_access(repo, user, body.from_project, master)
    source = ws.mappings_for_master(repo, body.from_project, master)
    if not source:
        raise HTTPException(400, f"'{body.from_project}' has no saved {master} mappings.")
    rows = [{k: m.get(k) for k in ("sap_structure", "view_name", "field_name", "is_mandatory", "mapping_type", "fixed_value")}
            | {"project_name": project, "master_type": master} for m in source]
    repo.upsert_mappings(rows)
    audit(repo, user, "mappings_copied", project, master, {"from": body.from_project, "fields": len(rows)})
    return {"copied": len(rows)}


@wsr.get("/mappings/export")
def export_mappings(project: str, master: str, user: Access, repo: Repo):
    """Mapping specification workbook, for review and sign-off."""
    return file_response(ws.mapping_spec(repo, project, master),
                         f"{project}_{slug(master)}_Mapping_Spec.xlsx", XLSX)


@wsr.get("/rules")
def get_rules(project: str, master: str, user: Access, repo: Repo):
    rules = repo.list_rules(project, master)
    return {"columns": ws.rules_template_columns(repo, project, master), "rows": rules}


@wsr.get("/rules/template")
def rules_template(project: str, master: str, user: Access, repo: Repo):
    cols = ws.rules_template_columns(repo, project, master)
    if not ws.rule_fields(repo, project, master):
        raise HTTPException(400, "No fields are mapped to 'Based on Fixed Rules' yet. Map them in Field Mapping first.")
    return file_response(ws.excel_template(cols, "Fixed Rules"),
                         f"{project}_{slug(master)}_Rules_Template.xlsx", XLSX)


@wsr.post("/rules/preview")
async def rules_preview(project: str, master: str, user: Access, repo: Repo, file: UploadFile = File(...)):
    df = await read_excel(file)
    rows = ws.records(df)
    current = repo.list_rules(project, master)
    return {"columns": [str(c) for c in df.columns], "rows": rows,
            "check": ws.column_check(list(df.columns), ws.rules_template_columns(repo, project, master)),
            "current_count": len(current)}


@wsr.put("/rules")
async def save_rules(project: str, master: str, user: Access, repo: Repo, file: UploadFile = File(...)):
    """Replaces the rules with the uploaded workbook. The file is sent again
    (rather than the previewed rows as JSON) so large rule sets stay small on the wire."""
    df = await read_excel(file)
    check = ws.column_check(list(df.columns), ws.rules_template_columns(repo, project, master))
    if check["missing"]:
        raise HTTPException(422, f"Columns missing from the file: {', '.join(check['missing'])}. "
                                 "Download the latest template.")
    rows = ws.records(df)
    repo.replace_rules(project, master, rows, user["username"])
    audit(repo, user, "rules_saved", project, master, {"rows": len(rows), "file": file.filename})
    return {"saved": len(rows)}


@wsr.get("/rules/history")
def rules_history(project: str, master: str, user: Access, repo: Repo):
    return repo.list_rule_snapshots(project, master)


@wsr.post("/rules/history/{snapshot_id}/restore")
def restore_rules(project: str, master: str, snapshot_id: str, user: Access, repo: Repo):
    snap = repo.get_rule_snapshot(snapshot_id)
    if not snap or snap["project_name"] != project or snap["master_type"] != master:
        raise HTTPException(404, "That rules version no longer exists.")
    repo.replace_rules(project, master, snap["rules"], user["username"])
    audit(repo, user, "rules_restored", project, master, {"snapshot": snapshot_id, "rows": len(snap["rules"])})
    return {"restored": len(snap["rules"])}


@wsr.get("/source-template")
def source_template(project: str, master: str, user: Access, repo: Repo):
    return file_response(ws.excel_template(ws.source_template_columns(repo, project, master), "User Data"),
                         f"{project}_{slug(master)}_Upload_Template.xlsx", XLSX)


@wsr.post("/source/preview")
async def source_preview(project: str, master: str, user: Access, repo: Repo, file: UploadFile = File(...)):
    df = await read_excel(file)
    return {"columns": [str(c) for c in df.columns], "rows": ws.records(df.head(200)), "total": len(df),
            "check": ws.column_check(list(df.columns), ws.source_template_columns(repo, project, master))}


@wsr.post("/generate")
async def generate(project: str, master: str, user: Access, repo: Repo, file: UploadFile = File(...)):
    df = await read_excel(file)
    if df.empty:
        raise HTTPException(400, "The source file has no data rows.")
    schema = load_schema(master)
    mappings = ws.mappings_for_master(repo, project, master)
    if not mappings:
        raise HTTPException(400, "No field mappings saved for this master yet.")
    rules = repo.list_rules(project, master)
    slocs = repo.list_storage_locations(project) if master == "Material Master" else []
    xml, report = engine.generate_payload(master, df, mappings, rules, schema, slocs)
    if stale := ws.numeric_rule_columns(rules, master):
        report.warn("rules_need_reupload", "-",
                    f"The rules dataset was uploaded before the leading-zero fix, so {', '.join(stale)} "
                    "values are stored as numbers (e.g. '00' became 0) and may not match your source data. "
                    "Upload the rules file again.")
    result = report.to_dict()
    filename = f"{project}_{slug(master)}_Migration_Payload.xml"
    run_id = None
    try:  # history is a convenience: never fail the generation because of it
        run_id = repo.add_run({
            "username": user["username"], "project_name": project, "master_type": master, "filename": filename,
            "source_file": file.filename, "source_records": result["source_records"],
            "total_rows": result["total_rows"], "warnings": len(result["warnings"]), "report": result,
            "xml_gz": base64.b64encode(gzip.compress(xml.encode("utf-8"))).decode("ascii")})
    except Exception:
        log.exception("could not store generation run")
    audit(repo, user, "xml_generated", project, master,
          {"source_records": result["source_records"], "total_rows": result["total_rows"],
           "warnings": len(result["warnings"]), "run_id": run_id})
    return {"filename": filename, "report": result, "xml": xml, "run_id": run_id}


@wsr.get("/runs")
def list_runs(project: str, master: str, user: Access, repo: Repo):
    return repo.list_runs(project, master)


@wsr.get("/runs/{run_id}")
def get_run(project: str, master: str, run_id: str, user: Access, repo: Repo):
    run = repo.get_run(run_id)
    if not run or run["project_name"] != project or run["master_type"] != master:
        raise HTTPException(404, "That run no longer exists.")
    return {k: v for k, v in run.items() if k != "xml_gz"}


@wsr.get("/runs/{run_id}/xml")
def download_run(project: str, master: str, run_id: str, user: Access, repo: Repo):
    run = repo.get_run(run_id)
    if not run or run["project_name"] != project or run["master_type"] != master:
        raise HTTPException(404, "That run no longer exists.")
    xml = gzip.decompress(base64.b64decode(run["xml_gz"]))
    return file_response(xml, run["filename"], "application/xml")


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
admin = APIRouter(prefix="/admin", tags=["admin"])


@admin.get("/users")
def admin_users(a: Admin, repo: Repo):
    return [public_user(u) for u in repo.list_users()]


class NewUserIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str
    role: str = "User"


@admin.post("/users", status_code=201)
def admin_create_user(body: NewUserIn, a: Admin, repo: Repo):
    username = body.username.strip()
    if body.role not in ("User", "Admin"):
        raise HTTPException(400, "Role must be User or Admin.")
    if err := validate_new_password(body.password):
        raise HTTPException(400, err)
    if repo.get_user_by_username(username):
        raise HTTPException(409, "That username is taken.")
    u = repo.create_user({"username": username, "password_hash": hash_password(body.password),
                          "role": body.role, "is_locked": False, "failed_attempts": 0})
    audit(repo, a, "user_created", details={"username": username, "role": body.role})
    return public_user(u)


class UserPatchIn(BaseModel):
    role: str | None = None
    is_locked: bool | None = None
    username: str | None = None


@admin.patch("/users/{user_id}")
def admin_update_user(user_id: str, body: UserPatchIn, a: Admin, repo: Repo):
    target = repo.get_user(user_id)
    if not target:
        raise HTTPException(404, "User not found.")
    fields: dict[str, Any] = {}
    if body.role is not None:
        if body.role not in ("User", "Admin"):
            raise HTTPException(400, "Role must be User or Admin.")
        if str(target["id"]) == str(a["id"]) and body.role != "Admin":
            raise HTTPException(400, "You can't remove your own Admin role.")
        fields["role"] = body.role
    if body.is_locked is not None:
        if str(target["id"]) == str(a["id"]) and body.is_locked:
            raise HTTPException(400, "You can't lock your own account.")
        fields["is_locked"] = body.is_locked
        if not body.is_locked:
            fields["failed_attempts"] = 0
    if body.username is not None:
        new = body.username.strip()
        if not new:
            raise HTTPException(400, "Username can't be empty.")
        other = repo.get_user_by_username(new)
        if other and str(other["id"]) != str(target["id"]):
            raise HTTPException(409, "That username is taken.")
        fields["username"] = new
    if fields:
        repo.update_user(target["id"], fields)
        audit(repo, a, "user_updated", details={"username": target["username"], **fields})
    return public_user({**target, **fields})


class ResetIn(BaseModel):
    new_password: str


@admin.post("/users/{user_id}/reset-password")
def admin_reset_password(user_id: str, body: ResetIn, a: Admin, repo: Repo):
    target = repo.get_user(user_id)
    if not target:
        raise HTTPException(404, "User not found.")
    if err := validate_new_password(body.new_password):
        raise HTTPException(400, err)
    repo.update_user(target["id"], {"password_hash": hash_password(body.new_password),
                                    "failed_attempts": 0, "is_locked": False})
    audit(repo, a, "password_reset", details={"username": target["username"]})
    return {"ok": True}


@admin.get("/permissions")
def admin_permissions(a: Admin, repo: Repo):
    users = {str(u["id"]): u["username"] for u in repo.list_users()}
    return [{**p, "username": users.get(str(p["user_id"]))} for p in repo.list_permissions()
            if str(p["user_id"]) in users]


class GrantIn(BaseModel):
    user_id: Any
    projects: list[str]
    masters: list[str]


@admin.post("/permissions")
def admin_grant(body: GrantIn, a: Admin, repo: Repo):
    target = repo.get_user(body.user_id)
    if not target:
        raise HTTPException(404, "User not found.")
    if not body.projects or not body.masters:
        raise HTTPException(400, "Choose at least one project and one master.")
    for m in body.masters:
        _check_master(m)
    count = 0
    for p in body.projects:
        for m in body.masters:
            repo.add_permission(target["id"], p, m)
            count += 1
    audit(repo, a, "permissions_granted", details={"username": target["username"], "projects": body.projects,
                                                   "masters": body.masters})
    return {"granted": count}


@admin.delete("/permissions/{permission_id}")
def admin_revoke(permission_id: str, a: Admin, repo: Repo):
    repo.delete_permission(permission_id)
    audit(repo, a, "permission_revoked", details={"permission_id": permission_id})
    return {"ok": True}


@admin.get("/projects/{project}/storage-locations")
def admin_slocs(project: str, a: Admin, repo: Repo):
    return repo.list_storage_locations(project)


@admin.get("/storage-locations/template")
def admin_sloc_template(a: Admin):
    import pandas as pd
    df = pd.DataFrame({"Plant Code": ["P100", "P200", "P300"], "Storage Location Code": ["SL01", "SL02", "SL01"]})
    return file_response(df.to_csv(index=False).encode(), "plant_sloc_template.csv", "text/csv")


@admin.post("/projects/{project}/storage-locations")
async def admin_sloc_upload(project: str, a: Admin, repo: Repo, file: UploadFile = File(...)):
    import io

    import pandas as pd
    data = await read_upload(file)
    try:
        df = pd.read_csv(io.BytesIO(data), dtype=str)
    except Exception as exc:
        raise HTTPException(400, f"Could not read the CSV: {exc}")
    if "Plant Code" not in df.columns or "Storage Location Code" not in df.columns:
        raise HTTPException(400, "CSV must contain 'Plant Code' and 'Storage Location Code' columns.")
    existing = {(r["plant_code"], r["storage_location_code"]) for r in repo.list_storage_locations(project)}
    to_add = []
    for _, row in df.iterrows():
        if pd.isna(row["Plant Code"]):
            continue
        p = str(row["Plant Code"]).strip().upper()
        s = str(row["Storage Location Code"]).strip().upper()
        if not p or p == "NAN" or (p, s) in existing:
            continue
        existing.add((p, s))
        to_add.append({"project_name": project, "plant_code": p, "storage_location_code": s})
    repo.add_storage_locations(to_add)
    audit(repo, a, "storage_locations_uploaded", project, "Material Master",
          {"rows": len(df), "added": len(to_add)})
    return {"processed": len(df), "added": len(to_add)}


@admin.get("/audit")
def admin_audit(a: Admin, repo: Repo, limit: int = 200):
    return repo.list_audit(min(max(limit, 1), 1000))


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = FastAPI(title="Expound Master Data Hub API", version="2.0.0",
              docs_url="/api/docs", openapi_url="/api/openapi.json")
# Payloads compress ~10x, which keeps them well under Vercel's 4.5 MB response limit.
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                       allow_methods=["*"], allow_headers=["*"])

for r in (auth, projects, wsr, admin):
    app.include_router(r, prefix="/api")


@app.get("/api/health")
def health():
    return {"ok": True, "masters": MASTER_TYPES}


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Something went wrong on the server. Please try again."}, status_code=500)
