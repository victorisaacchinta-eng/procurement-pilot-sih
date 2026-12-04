"""Access follows the account's current role, not the role in an older token.

Reuses the client and tokens from test_api, so the isolated test database
and the cleared LLM keys set up there apply here too.
"""
from app import auth

from .test_api import ADM, client


def test_demoted_admin_token_loses_admin_access(monkeypatch):
    assert client.get("/api/audit-log/export", headers=ADM).status_code == 200
    demoted = dict(auth.USERS["admin1"], role="officer")
    monkeypatch.setitem(auth.USERS, "admin1", demoted)

    r = client.get("/api/audit-log/export", headers=ADM)
    assert r.status_code == 403, r.text
    assert client.post("/api/admin/reset-demo", headers=ADM).status_code == 403
    assert client.get("/api/audit-log", headers=ADM).status_code == 200  # still an officer


def test_promoted_officer_gets_new_role(monkeypatch):
    off = client.post("/api/auth/login", json={"username": "officer1", "password": "officer123"}).json()
    h = {"Authorization": "Bearer " + off["access_token"]}
    assert client.get("/api/audit-log/export", headers=h).status_code == 403
    monkeypatch.setitem(auth.USERS, "officer1", dict(auth.USERS["officer1"], role="admin"))
    assert client.get("/api/audit-log/export", headers=h).status_code == 200
