"""Opt-in demo data for local development: MDH_DEMO=1 uvicorn server.main:app

Uses the in-memory repository, so nothing touches Supabase and everything is
lost on restart. Never set MDH_DEMO in Vercel.
"""
from server.repository import MemoryRepository
from server.security import hash_password


def demo_repository() -> MemoryRepository:
    repo = MemoryRepository()
    repo.create_user({"username": "admin", "password_hash": hash_password("Admin1234"), "role": "Admin"})
    user = repo.create_user({"username": "analyst", "password_hash": hash_password("Analyst123"), "role": "User"})
    repo.create_project("Global_Rollout_2026", "Material Master")
    repo.create_project("EU_Customers", "Customer Master")
    repo.add_permission(user["id"], "EU_Customers", "Customer Master")
    repo.add_storage_locations([{"project_name": "Global_Rollout_2026", "plant_code": p, "storage_location_code": s}
                                for p, s in [("1000", "0001"), ("1000", "0002"), ("2000", "0001")]])
    return repo
