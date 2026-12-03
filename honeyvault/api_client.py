"""服务端 API 客户端（零知识：只传密文与登录标识）。"""
from __future__ import annotations

from typing import Optional

import httpx


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class ApiClient:
    def __init__(self, base_url: str, token: Optional[str] = None, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # ------------------------------------------------------------ 内部

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _request(self, method: str, path: str, **kw):
        url = f"{self.base_url}{path}"
        try:
            r = httpx.request(method, url, headers=self._headers(), timeout=self.timeout, **kw)
        except httpx.HTTPError as exc:
            raise ApiError(f"无法连接服务端：{exc}") from exc
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except Exception:
                detail = r.text
            raise ApiError(str(detail), r.status_code)
        if not r.content:
            return {}
        return r.json()

    # ------------------------------------------------------------ 接口

    def health(self) -> dict:
        return self._request("GET", "/api/health")

    def register(self, login_id: str, auth: str, model_fp: str = "") -> dict:
        data = self._request(
            "POST", "/api/register",
            json={"login_id": login_id, "auth": auth, "model_fp": model_fp},
        )
        self.token = data.get("token", self.token)
        return data

    def login(self, login_id: str, auth: str) -> dict:
        data = self._request("POST", "/api/login", json={"login_id": login_id, "auth": auth})
        self.token = data.get("token", self.token)
        return data

    def get_vault(self) -> dict:
        return self._request("GET", "/api/vault")

    def get_version(self, version: int) -> dict:
        return self._request("GET", f"/api/vault/{version}")

    def put_vault(self, version: int, blob: str, model_fp: str = "") -> dict:
        return self._request(
            "PUT", "/api/vault",
            json={"version": version, "blob": blob, "model_fp": model_fp},
        )

    def versions(self) -> dict:
        return self._request("GET", "/api/vault/versions")

    def register_device(self, name: str, cli_version: int = 1) -> dict:
        return self._request(
            "POST", "/api/devices", json={"name": name, "cli_version": cli_version}
        )

    def audit(self, limit: int = 30) -> dict:
        return self._request("GET", f"/api/audit?limit={limit}")

    # ------------------------------------------------------------ 条目

    # 说明：这些接口传的都是客户端生成的密文与「检索信封」，
    # 服务端无法解密，也不需要知道主密码与 PIN。

    def list_items(self, **params) -> dict:
        qs = {k: v for k, v in params.items() if v not in (None, "", 0)}
        return self._request("GET", "/api/items", params=qs)

    def create_item(self, rec: dict) -> dict:
        return self._request("POST", "/api/items", json=rec)

    def create_items(self, recs: list[dict]) -> dict:
        """批量新增；返回 {"created": n, "failed": [{"index", "reason"}]}。"""
        return self._request("POST", "/api/items/batch", json=recs)

    def get_item(self, item_id: str) -> dict:
        return self._request("GET", f"/api/items/{item_id}")

    def patch_item(self, item_id: str, body: dict) -> dict:
        return self._request("PATCH", f"/api/items/{item_id}", json=body)

    def delete_item(self, item_id: str) -> dict:
        return self._request("DELETE", f"/api/items/{item_id}")

    def item_stats(self) -> dict:
        return self._request("GET", "/api/items/stats")
