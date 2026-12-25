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
    r.create_user({"username": "admin", "password_hash": hashlib.sha256(b"Kokil@4242").hexdigest(), "role": "Admin"})
    r.create_user({"username": "pranjali", "password_hash": hash_password("User1234"), "role": "User"})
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
    login(client, "admin", "Kokil@4242")
    stored = repo.get_user_by_username("admin")["password_hash"]
    assert stored.startswith("$2")
    login(client, "admin", "Kokil@4242")  # still works after upgrade


def test_lockout_after_failed_attempts(client, repo):
    for _ in range(4):
        assert client.post("/api/auth/login", json={"username": "pranjali", "password": "x"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "pranjali", "password": "x"}).status_code == 403
    assert repo.get_user_by_username("pranjali")["is_locked"]
    assert client.post("/api/auth/login", json={"username": "pranjali", "password": "User1234"}).status_code == 403


def test_requires_token(client):
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_user_sees_only_permitted_projects_and_server_enforces_it(client, repo):
    admin = login(client, "admin", "Kokil@4242")
    uid = repo.get_user_by_username("pranjali")["id"]
    assert client.post("/api/admin/permissions", headers=admin,
                       json={"user_id": uid, "projects": ["Alpha"], "masters": ["Customer Master"]}).json() == {"granted": 1}
    user = login(client, "pranjali", "User1234")
    projects = client.get("/api/projects", headers=user).json()
    assert projects == [{"project_name": "Alpha", "primary_master": "Customer Master", "masters": ["Customer Master"]}]
    assert client.get("/api/projects/Alpha/masters/Customer Master/summary", headers=user).status_code == 200
    assert client.get("/api/projects/Alpha/masters/Vendor Master/summary", headers=user).status_code == 403
    assert client.get("/api/projects/Beta/masters/Material Master/summary", headers=user).status_code == 403
    assert client.get("/api/admin/users", headers=user).status_code == 403


def test_mapping_validation_matches_original_rules(client):
    admin = login(client, "admin", "Kokil@4242")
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
    admin = login(client, "admin", "Kokil@4242")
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
    admin = login(client, "admin", "Kokil@4242")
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
    assert client.put(f"{base}/rules", headers=admin, json={"rows": prev["rows"]}).json() == {"saved": 1}

    src = xlsx([{"Customer Number": "C-1", "Company Code": 1000}, {"Customer Number": "C-2", "Company Code": 1000}])
    r = client.post(f"{base}/generate", headers=admin, files={"file": ("s.xlsx", src, "application/octet-stream")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["report"]["rows_per_sheet"]["General Data"] == 2
    assert "C-1" in body["xml"] and "RV" in body["xml"]


def test_admin_user_management(client, repo):
    admin = login(client, "admin", "Kokil@4242")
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
    user = login(client, "pranjali", "User1234")
    assert client.post("/api/auth/change-password", headers=user,
                       json={"current_password": "wrong", "new_password": "NewPass99"}).status_code == 400
    assert client.post("/api/auth/change-password", headers=user,
                       json={"current_password": "User1234", "new_password": "NewPass99"}).status_code == 200
    login(client, "pranjali", "NewPass99")


def test_storage_locations_upload(client, repo):
    admin = login(client, "admin", "Kokil@4242")
    csv = b"Plant Code,Storage Location Code\np100,sl01\nP100,SL01\nP200,SL02\n,\n"
    r = client.post("/api/admin/projects/Beta/storage-locations", headers=admin, files={"file": ("s.csv", csv, "text/csv")})
    assert r.json() == {"processed": 4, "added": 2}


def test_leading_zeros_kept_from_excel(client, repo):
    """'00' / '0100' typed as text in Excel must reach the XML unchanged."""
    admin = login(client, "admin", "Kokil@4242")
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
    admin = login(client, "admin", "Kokil@4242")
    repo.replace_rules("Alpha", "Customer Master", [{"Division": 0, "Company Code": "1000"}])  # pre-fix data
    s = client.get("/api/projects/Alpha/masters/Customer Master/summary", headers=admin).json()
    assert s["rules_numeric_keys"] == ["Division"]
    repo.replace_rules("Alpha", "Customer Master", [{"Division": "00", "Company Code": "1000"}])
    s = client.get("/api/projects/Alpha/masters/Customer Master/summary", headers=admin).json()
    assert s["rules_numeric_keys"] == []
