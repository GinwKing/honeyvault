"""服务端接口测试。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp())
os.environ["HV_DB"] = str(_TMP / "test.db")
os.environ["HV_SECRET"] = "test-secret"

from fastapi.testclient import TestClient  # noqa: E402

from honeyvault.server.app import app, init_db  # noqa: E402

AUTH = "dGVzdC1hdXRoLXRva2VuLTAwMDAwMDAwMDA="


@pytest.fixture(scope="module")
def client():
    init_db()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def account(client):
    login_id = f"user{os.urandom(4).hex()}"
    r = client.post("/api/register", json={"login_id": login_id, "auth": AUTH, "model_fp": "fp"})
    assert r.status_code == 200, r.text
    return login_id, {"Authorization": "Bearer " + r.json()["token"]}


def test_health(client):
    assert client.get("/api/health").json()["ok"] is True


def test_register_duplicate(client, account):
    login_id, _ = account
    r = client.post("/api/register", json={"login_id": login_id, "auth": AUTH})
    assert r.status_code == 409


def test_login_ok(client, account):
    login_id, _ = account
    r = client.post("/api/login", json={"login_id": login_id, "auth": AUTH})
    assert r.status_code == 200
    assert r.json()["version"] == 0


def test_login_bad_auth(client, account):
    login_id, _ = account
    r = client.post("/api/login", json={"login_id": login_id, "auth": "x" * 44})
    assert r.status_code == 401


def test_vault_roundtrip(client, account):
    _, headers = account
    blob = '{"hello":"world"}'
    assert client.put("/api/vault", json={"version": 1, "blob": blob}, headers=headers).status_code == 200
    got = client.get("/api/vault", headers=headers).json()
    assert got["version"] == 1 and got["blob"] == blob


def test_version_conflict(client, account):
    _, headers = account
    client.put("/api/vault", json={"version": 1, "blob": "a"}, headers=headers)
    r = client.put("/api/vault", json={"version": 1, "blob": "b"}, headers=headers)
    assert r.status_code == 409


def test_versions_list(client, account):
    _, headers = account
    for v in (1, 2, 3):
        client.put("/api/vault", json={"version": v, "blob": f"v{v}"}, headers=headers)
    data = client.get("/api/vault/versions", headers=headers).json()["versions"]
    assert [d["version"] for d in data] == [3, 2, 1]
    assert client.get("/api/vault/2", headers=headers).json()["blob"] == "v2"


def test_requires_auth(client):
    assert client.get("/api/vault").status_code == 401
    assert client.get("/api/vault", headers={"Authorization": "Bearer bad"}).status_code == 401


def test_lockout_after_failures(client):
    login_id = f"lock{os.urandom(4).hex()}"
    client.post("/api/register", json={"login_id": login_id, "auth": AUTH})
    for _ in range(5):
        client.post("/api/login", json={"login_id": login_id, "auth": "y" * 44})
    r = client.post("/api/login", json={"login_id": login_id, "auth": AUTH})
    assert r.status_code == 423


def test_device_and_audit(client, account):
    _, headers = account
    client.post("/api/devices", json={"name": "pc-a"}, headers=headers)
    client.post("/api/devices", json={"name": "pc-a"}, headers=headers)  # 幂等
    devices = client.post("/api/devices", json={"name": "pc-b"}, headers=headers).json()["devices"]
    assert {d["name"] for d in devices} >= {"pc-a", "pc-b"}
    assert client.get("/api/audit", headers=headers).json()["audit"]
