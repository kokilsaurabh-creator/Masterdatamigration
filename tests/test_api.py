import hashlib
import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from server import main
from server.repository import MemoryRepository
from server.security import hash_password

SECRET = "test-secret-that-is-long-enough-for-hs256"


@pytest.fixture
def repo():
    r = MemoryRepository()
    # admin has a LEGACY sha256 hash, as existing accounts do today
    r.create_user({"username": "admin", "password_hash": hashlib.sha256(b"Adm1n-Test-Only").hexdigest(), "role": "Admin"})
    r.create_user({"username": "tester", "password_hash": hash_password("User1234"), "role": "User"})
    r.create_project("Alpha", "Customer Master")
    r.create_project("Beta", "Material Master")
    return r


@pytest.fixture
def client(repo):
    main.app.dependency_overrides[main.get_repo] = lambda: repo
    main.app.dependency_overrides[main.get_secret] = lambda: SECRET
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def xlsx(rows):
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, index=False)
    return buf.getvalue()


def test_legacy_hash_login_upgrades_to_bcrypt(client, repo):
    login(client, "admin", "Adm1n-Test-Only")
    stored = repo.get_user_by_username("admin")["password_hash"]
    assert stored.startswith("$2")
    login(client, "admin", "Adm1n-Test-Only")  # still works after upgrade


def test_lockout_after_failed_attempts(client, repo):
    for _ in range(4):
        assert client.post("/api/auth/login", json={"username": "tester", "password": "x"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "tester", "password": "x"}).status_code == 403
    assert repo.get_user_by_username("tester")["is_locked"]
    assert client.post("/api/auth/login", json={"username": "tester", "password": "User1234"}).status_code == 403


def test_requires_token(client):
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_user_sees_only_permitted_projects_and_server_enforces_it(client, repo):
    admin = login(client, "admin", "Adm1n-Test-Only")
    uid = repo.get_user_by_username("tester")["id"]
    assert client.post("/api/admin/permissions", headers=admin,
                       json={"user_id": uid, "projects": ["Alpha"], "masters": ["Customer Master"]}).json() == {"granted": 1}
    user = login(client, "tester", "User1234")
    projects = client.get("/api/projects", headers=user).json()
    assert projects == [{"project_name": "Alpha", "primary_master": "Customer Master", "masters": ["Customer Master"]}]
    assert client.get("/api/projects/Alpha/masters/Customer Master/summary", headers=user).status_code == 200
    assert client.get("/api/projects/Alpha/masters/Vendor Master/summary", headers=user).status_code == 403
    assert client.get("/api/projects/Beta/masters/Material Master/summary", headers=user).status_code == 403
    assert client.get("/api/admin/users", headers=user).status_code == 403


def test_mapping_validation_matches_original_rules(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = "/api/projects/Alpha/masters/Customer Master"
    schema = client.get(f"{base}/schema", headers=admin).json()
    view = schema["views"][0]
    r = client.put(f"{base}/mappings", headers=admin, json={"view": view["name"], "items": []})
    assert r.status_code == 422
    mandatory = {e["field"] for e in r.json()["errors"]}
    assert mandatory == {f["description"] for f in view["fields"] if f["is_mandatory"]}

    items = [{"field_name": f["description"], "mapping_type": "Keep Blank"} for f in view["fields"]]
    items[0] = {"field_name": items[0]["field_name"], "mapping_type": "Fixed Values", "fixed_value": ""}
    r = client.put(f"{base}/mappings", headers=admin, json={"view": view["name"], "items": items})
    assert r.status_code == 422 and r.json()["errors"][0]["message"] == "Enter the fixed value."


def test_customer_and_vendor_mappings_no_longer_overwrite_each_other(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    for master, value in (("Customer Master", "CUST"), ("Vendor Master", "VEND")):
        base = f"/api/projects/Alpha/masters/{master}"
        view = next(v for v in client.get(f"{base}/schema", headers=admin).json()["views"] if v["name"] == "General Data")
        items = [{"field_name": f["description"], "mapping_type": "Fixed Values", "fixed_value": value}
                 for f in view["fields"]]
        assert client.put(f"{base}/mappings", headers=admin, json={"view": "General Data", "items": items}).status_code == 200
    for master, value in (("Customer Master", "CUST"), ("Vendor Master", "VEND")):
        rows = client.get(f"/api/projects/Alpha/masters/{master}/mappings", headers=admin).json()
        assert rows and {r["fixed_value"] for r in rows} == {value}


def test_end_to_end_customer_generation(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = "/api/projects/Alpha/masters/Customer Master"
    views = client.get(f"{base}/schema", headers=admin).json()["views"]
    gen = next(v for v in views if v["name"] == "General Data")
    items = []
    for f in gen["fields"]:
        if f["description"] == "Customer Number":
            items.append({"field_name": f["description"], "mapping_type": "Based on User Input"})
        elif f["is_mandatory"]:
            items.append({"field_name": f["description"], "mapping_type": "Based on Fixed Rules"})
        else:
            items.append({"field_name": f["description"], "mapping_type": "Keep Blank"})
    assert client.put(f"{base}/mappings", headers=admin, json={"view": "General Data", "items": items}).status_code == 200

    tpl = client.get(f"{base}/rules/template", headers=admin)
    assert tpl.status_code == 200
    cols = list(pd.read_excel(io.BytesIO(tpl.content)).columns)
    rule_cols = cols[6:]
    rule_row = {c: "" for c in cols} | {"Company Code": 1000} | {c: "RV" for c in rule_cols}
    prev = client.post(f"{base}/rules/preview", headers=admin,
                       files={"file": ("r.xlsx", xlsx([rule_row]), "application/octet-stream")}).json()
    assert prev["check"]["missing"] == []
    assert client.put(f"{base}/rules", headers=admin,
                      files={"file": ("r.xlsx", xlsx([rule_row]), "application/octet-stream")}).json() == {"saved": 1}

    src = xlsx([{"Customer Number": "C-1", "Company Code": 1000}, {"Customer Number": "C-2", "Company Code": 1000}])
    r = client.post(f"{base}/generate", headers=admin, files={"file": ("s.xlsx", src, "application/octet-stream")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["report"]["rows_per_sheet"]["General Data"] == 2
    assert "C-1" in body["xml"] and "RV" in body["xml"]


def test_admin_user_management(client, repo):
    admin = login(client, "admin", "Adm1n-Test-Only")
    r = client.post("/api/admin/users", headers=admin, json={"username": "new", "password": "short", "role": "User"})
    assert r.status_code == 400
    r = client.post("/api/admin/users", headers=admin, json={"username": "new", "password": "Passw0rd!", "role": "User"})
    uid = r.json()["id"]
    assert client.patch(f"/api/admin/users/{uid}", headers=admin, json={"is_locked": True}).json()["is_locked"]
    assert client.post(f"/api/admin/users/{uid}/reset-password", headers=admin, json={"new_password": "Another1"}).status_code == 200
    login(client, "new", "Another1")  # reset also unlocks
    me = repo.get_user_by_username("admin")["id"]
    assert client.patch(f"/api/admin/users/{me}", headers=admin, json={"role": "User"}).status_code == 400
    assert any(a["action"] == "password_reset" for a in client.get("/api/admin/audit", headers=admin).json())


def test_change_own_password(client):
    user = login(client, "tester", "User1234")
    assert client.post("/api/auth/change-password", headers=user,
                       json={"current_password": "wrong", "new_password": "NewPass99"}).status_code == 400
    assert client.post("/api/auth/change-password", headers=user,
                       json={"current_password": "User1234", "new_password": "NewPass99"}).status_code == 200
    login(client, "tester", "NewPass99")


def test_storage_locations_upload(client, repo):
    admin = login(client, "admin", "Adm1n-Test-Only")
    csv = b"Plant Code,Storage Location Code\np100,sl01\nP100,SL01\nP200,SL02\n,\n"
    r = client.post("/api/admin/projects/Beta/storage-locations", headers=admin, files={"file": ("s.csv", csv, "text/csv")})
    assert r.json() == {"processed": 4, "added": 2}


def test_leading_zeros_kept_from_excel(client, repo):
    """'00' / '0100' typed as text in Excel must reach the XML unchanged."""
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = "/api/projects/Alpha/masters/Customer Master"
    gen = next(v for v in client.get(f"{base}/schema", headers=admin).json()["views"] if v["name"] == "General Data")
    items = [{"field_name": f["description"],
              "mapping_type": "Based on User Input" if f["description"] == "Customer Number" or f["is_mandatory"]
              else "Keep Blank"} for f in gen["fields"]]
    assert client.put(f"{base}/mappings", headers=admin, json={"view": "General Data", "items": items}).status_code == 200

    rows = [{"Customer Number": "0000012345", "BP Grouping": "0001", "Company Code": 1000}]
    prev = client.post(f"{base}/source/preview", headers=admin,
                       files={"file": ("s.xlsx", xlsx(rows), "application/octet-stream")}).json()
    assert prev["rows"][0]["Customer Number"] == "0000012345"
    assert prev["rows"][0]["Company Code"] == "1000"  # real numbers still read cleanly
    body = client.post(f"{base}/generate", headers=admin,
                       files={"file": ("s.xlsx", xlsx(rows), "application/octet-stream")}).json()
    assert ">0000012345<" in body["xml"] and ">0001<" in body["xml"]


def test_rules_saved_as_numbers_are_flagged(client, repo):
    admin = login(client, "admin", "Adm1n-Test-Only")
    repo.replace_rules("Alpha", "Customer Master", [{"Division": 0, "Company Code": "1000"}])  # pre-fix data
    s = client.get("/api/projects/Alpha/masters/Customer Master/summary", headers=admin).json()
    assert s["rules_numeric_keys"] == ["Division"]
    repo.replace_rules("Alpha", "Customer Master", [{"Division": "00", "Company Code": "1000"}])
    s = client.get("/api/projects/Alpha/masters/Customer Master/summary", headers=admin).json()
    assert s["rules_numeric_keys"] == []


# ---------------------------------------------------------------------------
# helpers for the newer endpoints
# ---------------------------------------------------------------------------
def _map_general_data(client, headers, project="Alpha", master="Customer Master", rule_field=True):
    base = f"/api/projects/{project}/masters/{master}"
    gen = next(v for v in client.get(f"{base}/schema", headers=headers).json()["views"] if v["name"] == "General Data")
    items = []
    for f in gen["fields"]:
        if f["description"] in ("Customer Number", "Supplier", "Vendor Code"):
            t = "Based on User Input"
        elif f["is_mandatory"]:
            t = "Based on Fixed Rules" if rule_field else "Fixed Values"
        else:
            t = "Keep Blank"
        items.append({"field_name": f["description"], "mapping_type": t, "fixed_value": "FX" if t == "Fixed Values" else None})
    r = client.put(f"{base}/mappings", headers=headers, json={"view": "General Data", "items": items})
    assert r.status_code == 200, r.text
    return base


def test_password_change_signs_out_other_sessions(client):
    first = login(client, "tester", "User1234")
    second = login(client, "tester", "User1234")
    r = client.post("/api/auth/change-password", headers=second,
                    json={"current_password": "User1234", "new_password": "Changed99"})
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=first).status_code == 401
    fresh = {"Authorization": f"Bearer {r.json()['token']}"}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200


def test_admin_reset_signs_user_out(client, repo):
    user = login(client, "tester", "User1234")
    admin = login(client, "admin", "Adm1n-Test-Only")
    uid = repo.get_user_by_username("tester")["id"]
    client.post(f"/api/admin/users/{uid}/reset-password", headers=admin, json={"new_password": "Reset1234"})
    assert client.get("/api/auth/me", headers=user).status_code == 401


def test_legacy_login_token_survives_hash_upgrade(client):
    h = login(client, "admin", "Adm1n-Test-Only")  # this login upgrades the stored hash
    assert client.get("/api/auth/me", headers=h).status_code == 200


def test_project_name_rules(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    for bad in ["../x", "a/b", "-lead", "x" * 121, ""]:
        assert client.post("/api/projects", headers=admin, json={"project_name": bad, "master_type": "Material Master"}).status_code in (400, 422), bad
    assert client.post("/api/projects", headers=admin, json={"project_name": "EU Rollout_2026.v2", "master_type": "Material Master"}).status_code == 201
    assert client.post("/api/projects", headers=admin, json={"project_name": "Alpha", "master_type": "Material Master"}).status_code == 409


def test_upload_limits(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = _map_general_data(client, admin)
    object.__setattr__(main.settings, "max_upload_mb", 0.001)
    big = xlsx([{"Customer Number": f"C{i}"} for i in range(200)])
    assert client.post(f"{base}/source/preview", headers=admin, files={"file": ("s.xlsx", big, "x")}).status_code == 413
    object.__setattr__(main.settings, "max_upload_mb", 4.0)
    assert client.post(f"{base}/source/preview", headers=admin, files={"file": ("s.xlsx", b"", "x")}).status_code == 400
    assert client.post(f"{base}/source/preview", headers=admin, files={"file": ("s.xlsx", b"not excel", "x")}).status_code == 422
    buf = io.BytesIO()
    pd.DataFrame(columns=["Customer Number"]).to_excel(buf, index=False)
    empty = buf.getvalue()
    r = client.post(f"{base}/generate", headers=admin, files={"file": ("s.xlsx", empty, "x")})
    assert r.status_code == 400 and "no data rows" in r.json()["detail"]


def test_rules_require_template_columns_and_keep_history(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = _map_general_data(client, admin)
    cols = list(pd.read_excel(io.BytesIO(client.get(f"{base}/rules/template", headers=admin).content)).columns)
    r = client.put(f"{base}/rules", headers=admin, files={"file": ("r.xlsx", xlsx([{"Company Code": "1000"}]), "x")})
    assert r.status_code == 422 and "missing" in r.json()["detail"]

    v1 = [{c: "" for c in cols} | {"Company Code": "1000", cols[-1]: "FIRST"}]
    v2 = [{c: "" for c in cols} | {"Company Code": "1000", cols[-1]: "SECOND"}]
    for rows in (v1, v2):
        assert client.put(f"{base}/rules", headers=admin, files={"file": ("r.xlsx", xlsx(rows), "x")}).status_code == 200
    hist = client.get(f"{base}/rules/history", headers=admin).json()
    assert len(hist) == 1 and hist[0]["row_count"] == 1 and hist[0]["username"] == "admin"
    assert client.post(f"{base}/rules/history/{hist[0]['id']}/restore", headers=admin).json() == {"restored": 1}
    assert client.get(f"{base}/rules", headers=admin).json()["rows"][0][cols[-1]] == "FIRST"
    assert len(client.get(f"{base}/rules/history", headers=admin).json()) == 2  # restoring snapshots the current set too


def test_generation_runs_are_kept_and_downloadable(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = _map_general_data(client, admin, rule_field=False)
    src = xlsx([{"Customer Number": "C-77"}])
    gen = client.post(f"{base}/generate", headers=admin, files={"file": ("src.xlsx", src, "x")}).json()
    runs = client.get(f"{base}/runs", headers=admin).json()
    assert runs[0]["id"] == gen["run_id"] and runs[0]["total_rows"] == gen["report"]["total_rows"]
    dl = client.get(f"{base}/runs/{gen['run_id']}/xml", headers=admin)
    assert dl.status_code == 200 and dl.text == gen["xml"]
    assert client.get(f"{base}/summary", headers=admin).json()["last_run"]["id"] == gen["run_id"]
    # another master can't read this run
    assert client.get(f"/api/projects/Alpha/masters/Vendor Master/runs/{gen['run_id']}/xml", headers=admin).status_code == 404


def test_copy_mappings_between_projects_respects_access(client, repo):
    admin = login(client, "admin", "Adm1n-Test-Only")
    _map_general_data(client, admin, project="Alpha")
    r = client.post("/api/projects/Beta/masters/Customer Master/mappings/copy", headers=admin, json={"from_project": "Alpha"})
    assert r.status_code == 200 and r.json()["copied"] > 0
    a = client.get("/api/projects/Alpha/masters/Customer Master/mappings", headers=admin).json()
    b = client.get("/api/projects/Beta/masters/Customer Master/mappings", headers=admin).json()
    assert sorted((m["field_name"], m["mapping_type"]) for m in a) == sorted((m["field_name"], m["mapping_type"]) for m in b)

    uid = repo.get_user_by_username("tester")["id"]
    client.post("/api/admin/permissions", headers=admin, json={"user_id": uid, "projects": ["Beta"], "masters": ["Customer Master"]})
    user = login(client, "tester", "User1234")
    r = client.post("/api/projects/Beta/masters/Customer Master/mappings/copy", headers=user, json={"from_project": "Alpha"})
    assert r.status_code == 403  # no access to the source project


def test_mapping_spec_export(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    base = _map_general_data(client, admin)
    r = client.get(f"{base}/mappings/export", headers=admin)
    assert r.status_code == 200
    book = pd.read_excel(io.BytesIO(r.content), sheet_name=None)
    assert set(book) == {"About", "Field Mapping", "Summary"}
    fm = book["Field Mapping"]
    gd = fm[(fm["SAP View"] == "General Data") & (fm["Field Description"] == "Customer Number")]
    assert list(gd["Mapping Logic"]) == ["Based on User Input"]


def test_responses_are_compressed_and_hardened(client):
    admin = login(client, "admin", "Adm1n-Test-Only")
    r = client.get("/api/projects/Alpha/masters/Customer Master/schema", headers={**admin, "Accept-Encoding": "gzip"})
    assert r.headers.get("content-encoding") == "gzip"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_project_progress_only_lists_permitted_masters(client, repo):
    admin = login(client, "admin", "Adm1n-Test-Only")
    _map_general_data(client, admin)
    prog = client.get("/api/projects/Alpha/progress", headers=admin).json()
    assert [p["master"] for p in prog] == ["Material Master", "Vendor Master", "Customer Master"]
    cust = next(p for p in prog if p["master"] == "Customer Master")
    assert cust["mandatory_mapped"] >= 1 and cust["mandatory"] > cust["mandatory_mapped"]
    uid = repo.get_user_by_username("tester")["id"]
    client.post("/api/admin/permissions", headers=admin, json={"user_id": uid, "projects": ["Alpha"], "masters": ["Vendor Master"]})
    user = login(client, "tester", "User1234")
    assert [p["master"] for p in client.get("/api/projects/Alpha/progress", headers=user).json()] == ["Vendor Master"]
    assert client.get("/api/projects/Nope/progress", headers=user).status_code == 404
