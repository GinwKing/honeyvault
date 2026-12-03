"""接口文档一致性回归：按《接口文档.md》逐条打真实请求，核对状态码与响应结构。

为什么需要它：接口文档最容易"写的时候是对的，代码改了没跟上"。
这个脚本把文档里的断言变成可执行检查，改接口后跑一遍就知道文档是否过期。

隔离措施：
  · HV_DB 指向临时数据库，不污染 %APPDATA%\\HoneyVault\\server.db
  · 用 FastAPI TestClient（进程内），不占端口、不需要先启动 exe
  · 每个用例用独立账号名，避免锁定状态互相干扰

    python tools/verify_api_doc.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="hv_apidoc_"))
os.environ["HV_DB"] = str(TMP / "server.db")
os.environ.setdefault("HV_SECRET", "doc-verify-secret")

from fastapi.testclient import TestClient  # noqa: E402

from honeyvault.kdf import derive_auth  # noqa: E402
from honeyvault.server.app import app  # noqa: E402

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  ← {detail}" if detail and not cond else ""))


def auth_of(login_id: str, mpw: str, pin: str) -> str:
    """与 honeyvault/service.py 的 auth_salt_for + kdf.derive_auth 等价。"""
    import hashlib

    salt = hashlib.sha256(("hv-login:" + login_id.strip().lower()).encode()).digest()[:16]
    from honeyvault.config import Params

    return derive_auth(mpw, pin, salt, Params())


def main() -> int:
    with TestClient(app) as c:
        print("\n[1] GET /api/health")
        r = c.get("/api/health")
        d = r.json()
        check("200", r.status_code == 200)
        check("字段 ok/time", set(d) == {"ok", "time"}, str(d))
        check("ok 为 true", d["ok"] is True)

        print("\n[2] POST /api/register")
        login = "doc@verify.local"
        a = auth_of(login, "Master#2026", "246810")
        check("auth 长度 44", len(a) == 44, str(len(a)))
        r = c.post("/api/register", json={"login_id": login, "auth": a,
                                          "model_fp": "pin6:aaaa,alnum:bbbb"})
        d = r.json()
        check("200", r.status_code == 200)
        check("字段 user_id/token", set(d) == {"user_id", "token"}, str(d))
        token = d.get("token", "")
        check("token 40 字符且以 = 结尾", len(token) == 40 and token.endswith("="), token)

        r = c.post("/api/register", json={"login_id": login, "auth": a})
        check("重复注册 409", r.status_code == 409, str(r.status_code))
        check("detail 为字符串", isinstance(r.json().get("detail"), str), str(r.json()))

        r = c.post("/api/register", json={"login_id": "ab", "auth": a})
        check("login_id 过短 422", r.status_code == 422, str(r.status_code))
        check("422 的 detail 是数组", isinstance(r.json().get("detail"), list), str(r.json()))
        r = c.post("/api/register", json={"login_id": "okname", "auth": "short"})
        check("auth 过短 422", r.status_code == 422, str(r.status_code))

        print("\n[3] 鉴权")
        r = c.get("/api/vault")
        check("无 token 401", r.status_code == 401, str(r.status_code))
        check("detail=缺少凭证", r.json().get("detail") == "缺少凭证", str(r.json()))
        r = c.get("/api/vault", headers={"Authorization": "Bearer not-a-token"})
        check("坏 token 401", r.status_code == 401, str(r.status_code))
        check("detail=登录已失效", "登录已失效" in r.json().get("detail", ""), str(r.json()))
        r = c.get("/api/vault", headers={"Authorization": token})
        check("缺 Bearer 前缀 401", r.status_code == 401, str(r.status_code))

        H = {"Authorization": f"Bearer {token}"}

        print("\n[4] POST /api/login")
        r = c.post("/api/login", json={"login_id": login, "auth": a})
        d = r.json()
        check("200", r.status_code == 200)
        check("字段 token/version", set(d) == {"token", "version"}, str(d))
        check("空库 version=0", d["version"] == 0, str(d["version"]))
        r = c.post("/api/login", json={"login_id": login,
                                       "auth": auth_of(login, "Master#2026", "111111")})
        check("PIN 错 401", r.status_code == 401, str(r.status_code))
        check("不区分账号/密码错误", r.json().get("detail") == "账号或主密码不正确", str(r.json()))
        r = c.post("/api/login", json={"login_id": "nobody@x", "auth": a})
        check("账号不存在也是 401 同一句话", r.status_code == 401
              and r.json().get("detail") == "账号或主密码不正确")

        print("\n[5] 锁定规则（MAX_FAIL=5）")
        lock_login = "lock@verify.local"
        lock_auth = auth_of(lock_login, "Master#2026", "246810")
        c.post("/api/register", json={"login_id": lock_login, "auth": lock_auth})
        codes = []
        for i in range(5):
            rr = c.post("/api/login", json={"login_id": lock_login,
                                            "auth": auth_of(lock_login, "Wrong#2026", "246810")})
            codes.append(rr.status_code)
        check("前 4 次 401", codes[:4] == [401, 401, 401, 401], str(codes))
        check("第 5 次直接 423", codes[4] == 423, str(codes))
        rr = c.post("/api/login", json={"login_id": lock_login, "auth": lock_auth})
        check("锁定期内正确 auth 也 423", rr.status_code == 423, str(rr.status_code))
        check("detail 含剩余秒数", "秒后再试" in rr.json().get("detail", ""), str(rr.json()))

        print("\n[6] PUT /api/vault")
        blob = '{"format":"honeyvault/1","version":1,"cells":[]}'
        r = c.put("/api/vault", json={"version": 1, "blob": blob, "model_fp": "pin6:aaaa"},
                  headers=H)
        check("首次上传 200", r.status_code == 200, str(r.status_code))
        check("返回 version", r.json() == {"version": 1}, str(r.json()))
        r = c.put("/api/vault", json={"version": 1, "blob": blob}, headers=H)
        check("同版本重复上传 409", r.status_code == 409, str(r.status_code))
        check("detail 带服务端版本", "v1" in r.json().get("detail", ""), str(r.json()))
        r = c.put("/api/vault", json={"version": 0, "blob": blob}, headers=H)
        check("version=0 也是 409", r.status_code == 409, str(r.status_code))
        r = c.put("/api/vault", json={"version": 5, "blob": blob}, headers=H)
        check("跳号允许（v1→v5）", r.status_code == 200, str(r.status_code))

        print("\n[7] GET /api/vault")
        r = c.get("/api/vault", headers=H)
        d = r.json()
        check("200", r.status_code == 200)
        check("字段 version/blob/model_fp/updated_at",
              set(d) == {"version", "blob", "model_fp", "updated_at"}, str(set(d)))
        check("返回最新版本 v5", d["version"] == 5, str(d["version"]))
        check("blob 原样返回", d["blob"] == blob, d["blob"][:40])
        tok2 = c.post("/api/register",
                      json={"login_id": "empty@verify.local", "auth": a}).json()["token"]
        r = c.get("/api/vault", headers={"Authorization": f"Bearer {tok2}"})
        d = r.json()
        check("空库 200 且 version=0", r.status_code == 200 and d["version"] == 0, str(d))
        check("空库 blob 为空串", d["blob"] == "", repr(d["blob"]))

        print("\n[8] GET /api/vault/versions")
        r = c.get("/api/vault/versions", headers=H)
        d = r.json()
        check("200 且字段 versions", r.status_code == 200 and set(d) == {"versions"}, str(set(d)))
        items = d["versions"]
        check("倒序：5 在后 1 在前", [i["version"] for i in items] == [5, 1],
              str([i["version"] for i in items]))
        check("每项字段 version/size/updated_at",
              set(items[0]) == {"version", "size", "updated_at"}, str(set(items[0])))
        check("size 与 blob 字符数一致", items[0]["size"] == len(blob), str(items[0]["size"]))

        print("\n[9] GET /api/vault/{version}")
        r = c.get("/api/vault/1", headers=H)
        d = r.json()
        check("200", r.status_code == 200)
        check("字段 version/blob/updated_at（不含 model_fp）",
              set(d) == {"version", "blob", "updated_at"}, str(set(d)))
        r = c.get("/api/vault/99", headers=H)
        check("不存在的版本 404", r.status_code == 404, str(r.status_code))
        check("detail=版本不存在", r.json().get("detail") == "版本不存在", str(r.json()))
        r = c.get("/api/vault/abc", headers=H)
        check("非整数路径 422", r.status_code == 422, str(r.status_code))

        print("\n[10] POST /api/devices")
        r = c.post("/api/devices", json={"name": "Ginws", "cli_version": 1}, headers=H)
        d = r.json()
        check("200 且字段 devices", r.status_code == 200 and set(d) == {"devices"}, str(set(d)))
        check("返回全量设备", len(d["devices"]) == 1, str(d["devices"]))
        check("每项字段 name/cli_version/last_seen",
              set(d["devices"][0]) == {"name", "cli_version", "last_seen"}, str(set(d["devices"][0])))
        r = c.post("/api/devices", json={"name": "Ginws", "cli_version": 2}, headers=H)
        check("同名幂等且不新增", len(r.json()["devices"]) == 1, str(r.json()))
        check("cli_version 被更新", r.json()["devices"][0]["cli_version"] == 2, str(r.json()))
        r = c.post("/api/devices", json={"cli_version": 1}, headers=H)
        check("缺 name 422", r.status_code == 422, str(r.status_code))

        print("\n[11] GET /api/audit")
        r = c.get("/api/audit", headers=H)
        d = r.json()
        check("200 且字段 audit", r.status_code == 200 and set(d) == {"audit"}, str(set(d)))
        row = d["audit"][0]
        check("每项字段 action/detail/ip/ok/ts",
              set(row) == {"action", "detail", "ip", "ok", "ts"}, str(set(row)))
        check("ip 恒为空串", all(x["ip"] == "" for x in d["audit"]), str(row["ip"]))
        check("ok 为整数", isinstance(row["ok"], int), type(row["ok"]).__name__)
        actions = {x["action"] for x in d["audit"]}
        check("action 只出现三种", actions <= {"register", "login", "vault_push"}, str(actions))
        print("\n[11b] 审计筛选（白名单参数化）")
        rows_all = c.get("/api/audit?limit=200", headers=H).json()["audit"]
        check("limit=200 上限内正常", len(rows_all) >= 3, str(len(rows_all)))
        r = c.get("/api/audit?limit=201", headers=H)
        check("limit=201 超上限 422", r.status_code == 422, str(r.status_code))
        check("422 detail 是数组", isinstance(r.json().get("detail"), list), str(r.json()))
        r = c.get("/api/audit?limit=0", headers=H)
        check("limit=0 → 422", r.status_code == 422, str(r.status_code))
        r = c.get("/api/audit?limit=-1", headers=H)
        check("limit=-1 → 422（旧版会返回全部）", r.status_code == 422, str(r.status_code))

        r = c.get("/api/audit?action=login", headers=H)
        rows = r.json()["audit"]
        check("action=login 只返回登录", bool(rows) and all(x["action"] == "login" for x in rows),
              str({x["action"] for x in rows}))
        r = c.get("/api/audit?action=vault_push", headers=H)
        check("action=vault_push 生效",
              all(x["action"] == "vault_push" for x in r.json()["audit"]), str(r.json()))
        r = c.get("/api/audit?ok=0", headers=H)
        check("ok=0 只返回失败", all(x["ok"] == 0 for x in r.json()["audit"]), str(r.json()))
        r = c.get("/api/audit?since=2000-01-01", headers=H)
        check("since 过去日期返回全部", len(r.json()["audit"]) == len(rows_all),
              f'{len(r.json()["audit"])} vs {len(rows_all)}')
        r = c.get("/api/audit?since=2999-01-01", headers=H)
        check("since 未来日期返回空", r.json()["audit"] == [], str(r.json()))
        r = c.get("/api/audit?action=login&ok=1&limit=1", headers=H)
        rows = r.json()["audit"]
        check("组合条件生效", len(rows) <= 1 and all(x["action"] == "login" and x["ok"] == 1
                                                   for x in rows), str(rows))

        print("\n[11c] 白名单与注入防护")
        r = c.get("/api/audit?action=drop", headers=H)
        check("非白名单 action → 400（不是 422）", r.status_code == 400, str(r.status_code))
        check("400 detail 是字符串", isinstance(r.json().get("detail"), str), str(r.json()))
        r = c.get("/api/audit?action=login' OR '1'='1", headers=H)
        check("OR 注入被白名单挡住", r.status_code == 400, str(r.status_code))
        r = c.get("/api/audit?action=login%20UNION%20SELECT%20*%20FROM%20users--", headers=H)
        check("UNION 注入被白名单挡住", r.status_code == 400, str(r.status_code))
        r = c.get("/api/audit?since=2026-02-31", headers=H)
        check("形状对但日期不存在 → 400", r.status_code == 400, str(r.status_code))
        r = c.get("/api/audit?since=notadate", headers=H)
        check("日期格式错 → 422", r.status_code == 422, str(r.status_code))
        r = c.get("/api/audit?ok=2", headers=H)
        check("ok=2 越界 → 422", r.status_code == 422, str(r.status_code))
        check("注入尝试后查询仍正常", c.get("/api/audit", headers=H).status_code == 200)

        print("\n[12] GET /panel")
        r = c.get("/panel")
        t = r.text
        check("200 且 HTML", r.status_code == 200 and "<!DOCTYPE html>" in t)
        check("五个独立页面", t.count('<section class="view"') == 5,
              str(t.count('<section class="view"')))
        check("四个数据页各有搜索栏与分页控件",
              t.count("data-search-input=") == 4
              and t.count('class="pager" data-pager=') == 4)
        r = c.get("/panel?fragment=1")
        check("fragment=1 无 HTML 外壳", "<!DOCTYPE" not in r.text and "id=\"console\"" in r.text)

        r = c.get("/panel?action=login&ok=1")
        check("面板：筛选表单存在",
              'class="filterbar"' in r.text and 'method="get"' in r.text)
        check("面板：有筛选时直接落在审计页",
              'id="view-audit" data-view="audit">' in r.text)
        check("面板：下拉回填选中项", 'value="login" selected' in r.text)
        check("面板：卡片头显示筛选后条数", "筛选后" in r.text)
        r = c.get("/panel?action=drop")
        check("面板：非法 action 被忽略而不是报错", r.status_code == 200)

        print("\n[13] OpenAPI")
        r = c.get("/openapi.json")
        paths = r.json()["paths"]
        # 整库快照 8 条 + 条目级 4 条（/api/items、/batch、/stats、/{item_id}）
        required = {
            "/api/items": {"get", "post"},
            "/api/items/batch": {"post"},
            "/api/items/stats": {"get"},
            "/api/items/{item_id}": {"get", "patch", "delete"},
        }
        check("12 个路径（含条目级 4 个）", len(paths) == 12, str(sorted(paths)))
        for path, methods in required.items():
            got = set(paths.get(path, {}))
            check(f"条目接口 {path} 方法齐全", methods <= got, str(sorted(got)))
        check("/panel 不在 schema 里", "/panel" not in paths, str(sorted(paths)))

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  -", name)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
