"""服务端：零知识密文仓库。

职责边界（这是整套设计的关键）：
    服务端**只**做四件事：账号认证、密文版本存储、多设备同步、失败审计。
    它不持有任何能解密用户数据的密钥，也永远不知道 MPW 和 PIN——
    即使数据库被完整拖走，攻击者得到的也只是和本地文件一样的密文。

所以服务端不是一个"可信第三方"，而是论文里说的 honest-but-curious 的
数据云端。安全边界全部落在客户端。

启动： python run_server.py
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import items_store, runtime

DB_PATH = Path(os.environ.get("HV_DB", str(runtime.SERVER_DB)))
TOKEN_SECRET = os.environ.get("HV_SECRET", "dev-secret-change-me").encode()
TOKEN_TTL = 12 * 3600
MAX_FAIL = 5
LOCK_SECONDS = 300

# 审计查询的取值白名单。查询能力收敛成「固定几个参数 + 固定 SQL」，
# 不提供任何形式的自由 SQL 或字段名注入面。
AUDIT_ACTIONS = ("register", "login", "vault_push")
AUDIT_MAX_LIMIT = 200

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="HoneyVault 服务端（零知识密文仓库）",
    version="0.1.0",
    lifespan=lifespan,
    description=(
        "本服务端只做四件事：账号认证、密文版本存储、多设备同步、失败审计。\n\n"
        "它**不持有任何能解密用户数据的密钥**，也永远不知道主密码和交易 PIN。\n\n"
        "- 中文控制台（推荐）：[/panel](/panel) —— 看账号表、密文版本链、审计日志\n"
        "- 健康检查：[/api/health](/api/health)\n\n"
        "> 注意：以下接口的按钮文字（Try it out / Execute）是 Swagger UI 自带的英文，"
        "无法汉化；要看中文请用 /panel。"
    ),
)


# ------------------------------------------------------------------ 数据库

def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with closing(connect()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                login_id TEXT UNIQUE NOT NULL,
                auth_hash TEXT NOT NULL,
                auth_salt TEXT NOT NULL,
                fail_count INTEGER DEFAULT 0,
                locked_until REAL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS vaults (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                version INTEGER NOT NULL,
                blob TEXT NOT NULL,
                model_fp TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, version)
            );
            CREATE TABLE IF NOT EXISTS devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                cli_version INTEGER DEFAULT 0,
                last_seen TEXT NOT NULL,
                UNIQUE(user_id, name)
            );
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                login_id TEXT,
                action TEXT NOT NULL,
                detail TEXT DEFAULT '',
                ip TEXT DEFAULT '',
                ok INTEGER DEFAULT 1,
                ts TEXT NOT NULL
            );
            """
        )
        # 条目级表结构放在 items_store 里，保证「服务端」与「本地校验」用同一份定义
        conn.executescript(items_store.SCHEMA)
        conn.commit()


def now_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def audit(conn, user_id, login_id, action, detail="", ip="", ok=1) -> None:
    conn.execute(
        "INSERT INTO audit(user_id, login_id, action, detail, ip, ok, ts) VALUES (?,?,?,?,?,?,?)",
        (user_id, login_id, action, detail, ip, ok, now_str()),
    )


# ------------------------------------------------------------------ 认证

def _hash_auth(auth: str, salt_hex: str) -> str:
    """对客户端提交的登录标识再做一次加盐散列：库被拖走也无法直接登录。"""
    return hashlib.pbkdf2_hmac(
        "sha256", auth.encode(), bytes.fromhex(salt_hex), 100_000
    ).hex()


def issue_token(user_id: int) -> str:
    exp = int(time.time()) + TOKEN_TTL
    body = f"{user_id}.{exp}".encode()
    sig = hmac.new(TOKEN_SECRET, body, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(body + b"." + sig).decode()


def verify_token(token: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(token.encode())
        # 签名是裸字节，可能恰好包含 b"."，所以按固定长度切分而不是用 split：
        # 结构固定为 body + b"." + 16 字节签名
        body, sig = raw[:-17], raw[-16:]
        uid_b, exp_b = body.split(b".", 1)
        expect = hmac.new(TOKEN_SECRET, body, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(sig, expect):
            raise ValueError("bad signature")
        if int(exp_b) < time.time():
            raise ValueError("expired")
        return int(uid_b)
    except Exception:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")


def current_user(authorization: Optional[str] = Header(None)) -> int:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="缺少凭证")
    return verify_token(authorization.split(" ", 1)[1].strip())


# ------------------------------------------------------------------ 契约

class RegisterIn(BaseModel):
    login_id: str = Field(min_length=3, max_length=64)
    auth: str = Field(min_length=16)
    model_fp: str = ""


class LoginIn(BaseModel):
    login_id: str
    auth: str


class VaultIn(BaseModel):
    version: int
    blob: str
    model_fp: str = ""


class DeviceIn(BaseModel):
    name: str
    cli_version: int = 1


# ------------------------------------------------------------------ 路由

@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "time": now_str()}


@app.get("/panel", response_class=HTMLResponse, include_in_schema=False)
def panel(request: Request, fragment: int = 0, action: str = "", ok: str = "",
          since: str = "", view: str = "", q: str = "") -> str:
    """中文服务端控制台：总览 / 账号表 / 密文版本链 / 审计日志 / 登录设备。

    `?fragment=1` 只返回内容段，页面里的脚本用它做局部刷新——
    整页 reload 会清掉滚动位置和键盘焦点，读长审计表时很难受。

    `view` / `q` 是视图状态（当前页面、搜索词），只影响初始渲染，不参与 SQL；
    `action` / `ok` / `since` 才走白名单 WHERE。分开传，避免视图参数污染查询。

    db 与 port 必须显式传：接口写的是 DB_PATH（可被 HV_DB 覆盖），
    而 render_html 默认读 runtime.SERVER_DB。不传的话一旦设了 HV_DB，
    就会「接口写 A 库、面板读 B 库」，页面上永远是空数据（审查 P0 A1）。
    """
    from ..panel import render_html

    return render_html(
        db=DB_PATH,
        port=request.url.port or 8765,
        fragment=bool(fragment),
        filters={"action": action, "ok": ok, "since": since,
                 "view": view, "q": q},
    )


@app.post("/api/register")
def register(body: RegisterIn) -> dict:
    salt = secrets.token_hex(16)
    with closing(connect()) as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE login_id=?", (body.login_id,)).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail="该账号已存在")
        cur = conn.execute(
            "INSERT INTO users(login_id, auth_hash, auth_salt, created_at) VALUES (?,?,?,?)",
            (body.login_id, _hash_auth(body.auth, salt), salt, now_str()),
        )
        audit(conn, cur.lastrowid, body.login_id, "register", body.model_fp)
        conn.commit()
        uid = cur.lastrowid
    return {"user_id": uid, "token": issue_token(uid)}


@app.post("/api/login")
def login(body: LoginIn) -> dict:
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM users WHERE login_id=?", (body.login_id,)).fetchone()
        if not row:
            audit(conn, None, body.login_id, "login", "no such user", ok=0)
            conn.commit()
            raise HTTPException(status_code=401, detail="账号或主密码不正确")

        if row["locked_until"] and row["locked_until"] > time.time():
            wait = int(row["locked_until"] - time.time())
            audit(conn, row["id"], body.login_id, "login", "locked", ok=0)
            conn.commit()
            raise HTTPException(status_code=423, detail=f"尝试次数过多，请 {wait} 秒后再试")

        if _hash_auth(body.auth, row["auth_salt"]) != row["auth_hash"]:
            fails = row["fail_count"] + 1
            if fails >= MAX_FAIL:
                # 这一次就是压垮骆驼的那一次：直接告知已锁定。
                # 若仍返回 401，用户（和攻击者）要再试一次才知道被锁，
                # 等于白送一次"账号存在且已锁定"的额外信息。
                conn.execute(
                    "UPDATE users SET fail_count=0, locked_until=? WHERE id=?",
                    (time.time() + LOCK_SECONDS, row["id"]),
                )
                audit(conn, row["id"], body.login_id, "login",
                      f"locked after {fails} fails", ok=0)
                conn.commit()
                raise HTTPException(
                    status_code=423, detail=f"尝试次数过多，请 {LOCK_SECONDS} 秒后再试"
                )
            conn.execute(
                "UPDATE users SET fail_count=? WHERE id=?", (fails, row["id"])
            )
            audit(conn, row["id"], body.login_id, "login", f"bad auth #{fails}", ok=0)
            conn.commit()
            raise HTTPException(status_code=401, detail="账号或主密码不正确")

        conn.execute("UPDATE users SET fail_count=0, locked_until=0 WHERE id=?", (row["id"],))
        v = conn.execute(
            "SELECT MAX(version) AS v FROM vaults WHERE user_id=?", (row["id"],)
        ).fetchone()
        audit(conn, row["id"], body.login_id, "login", "ok")
        conn.commit()
    return {"token": issue_token(row["id"]), "version": v["v"] or 0}


@app.get("/api/vault")
def get_vault(uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT version, blob, model_fp, updated_at FROM vaults "
            "WHERE user_id=? ORDER BY version DESC LIMIT 1",
            (uid,),
        ).fetchone()
    if not row:
        return {"version": 0, "blob": "", "model_fp": "", "updated_at": ""}
    return dict(row)


@app.put("/api/vault")
def put_vault(body: VaultIn, uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        latest = conn.execute(
            "SELECT MAX(version) AS v FROM vaults WHERE user_id=?", (uid,)
        ).fetchone()["v"] or 0
        if body.version <= latest:
            raise HTTPException(status_code=409, detail=f"版本冲突：服务端已是 v{latest}")
        conn.execute(
            "INSERT INTO vaults(user_id, version, blob, model_fp, updated_at) VALUES (?,?,?,?,?)",
            (uid, body.version, body.blob, body.model_fp, now_str()),
        )
        audit(conn, uid, None, "vault_push", f"v{body.version} {len(body.blob)}B")
        conn.commit()
    return {"version": body.version}


@app.get("/api/vault/versions")
def list_versions(uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT version, length(blob) AS size, updated_at FROM vaults "
            "WHERE user_id=? ORDER BY version DESC",
            (uid,),
        ).fetchall()
    return {"versions": [dict(r) for r in rows]}


@app.get("/api/vault/{version}")
def get_version(version: int, uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT version, blob, updated_at FROM vaults WHERE user_id=? AND version=?",
            (uid, version),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="版本不存在")
    return dict(row)


@app.post("/api/devices")
def register_device(body: DeviceIn, uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO devices(user_id, name, cli_version, last_seen) VALUES (?,?,?,?) "
            "ON CONFLICT(user_id, name) DO UPDATE SET cli_version=?, last_seen=?",
            (uid, body.name, body.cli_version, now_str(), body.cli_version, now_str()),
        )
        conn.commit()
        rows = conn.execute(
            "SELECT name, cli_version, last_seen FROM devices WHERE user_id=?", (uid,)
        ).fetchall()
    return {"devices": [dict(r) for r in rows]}


@app.get("/api/audit")
def get_audit(
    action: Optional[str] = None,
    ok: Optional[int] = Query(None, ge=0, le=1),
    since: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(30, ge=1, le=AUDIT_MAX_LIMIT),
    uid: int = Depends(current_user),
) -> dict:
    """审计日志查询（白名单参数化）。

    三条硬约束，少一条就不算安全查询：
      1. `user_id=?` 永远是第一个 WHERE 条件，且只来自 token，不接受客户端传；
      2. 表名、字段名、排序方向全部写死在代码里，绝不从请求里取——占位符救不了
         `ORDER BY` 注入，所以那条路径必须根本不存在；
      3. 取值受限的字段先校验再进 SQL（action 走白名单，ok/limit/since 走类型与范围），
         其余一律参数绑定。

    错误码分工：格式/范围不合法由 FastAPI 返回 422（detail 为数组），
    取值不在白名单属于业务规则，返回 400（detail 为字符串）。
    """
    if action is not None and action not in AUDIT_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"action 只能是 {' / '.join(AUDIT_ACTIONS)} 之一",
        )

    sql = "SELECT action, detail, ip, ok, ts FROM audit WHERE user_id=?"
    args: list = [uid]
    if action:
        sql += " AND action=?"
        args.append(action)
    if ok is not None:
        sql += " AND ok=?"
        args.append(ok)
    if since:
        # 正则只保证形状，这里再确认真实日期（2026-02-31 过不了）
        try:
            datetime.strptime(since, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="since 不是合法日期")
        sql += " AND ts>=?"
        args.append(since + " 00:00:00")
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)

    with closing(connect()) as conn:
        rows = conn.execute(sql, args).fetchall()
    return {"audit": [dict(r) for r in rows]}


# ------------------------------------------------------------------ 条目

# 条目接口的定位：服务端只做「密文 + 检索信封」的存取与分页，
# 不懂加密、不写业务规则。校验与业务判断都在 items_store 里，
# 这样 CLI、GUI、HTTP 三条入口共用同一套规则，不会各写一遍。


class ItemIn(BaseModel):
    """新增条目。ciphertext 由客户端生成，服务端只当字符串存。"""

    id: str = Field(min_length=8, max_length=64)
    category: str
    institution: str
    ciphertext: str
    tags: list[str] = []
    account_tail: str = ""
    username: str = ""
    fmt: str = ""
    source: str = "manual"
    simulated: int = 1
    strength: int = 3
    created_at: str = ""
    updated_at: str = ""


class ItemPatch(BaseModel):
    """局部更新。item_version 必填——没有它就无法判断"改的是不是我看到的那版"。"""

    item_version: int
    category: Optional[str] = None
    institution: Optional[str] = None
    ciphertext: Optional[str] = None
    tags: Optional[list[str]] = None
    account_tail: Optional[str] = None
    username: Optional[str] = None
    fmt: Optional[str] = None
    source: Optional[str] = None
    strength: Optional[int] = None


def _item_call(fn, *args, **kw):
    """把存储层的三个异常翻译成 HTTP 状态码，避免每个路由抄一遍。"""
    try:
        return fn(*args, **kw)
    except items_store.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except items_store.NotFound:
        raise HTTPException(status_code=404, detail="条目不存在")
    except items_store.Conflict as exc:
        raise HTTPException(status_code=409,
                            detail=f"版本冲突：服务端为 {exc.server_version}")


@app.get("/api/items/stats")
def items_stats(uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        return _item_call(items_store.stats, conn, uid)


@app.get("/api/items")
def list_items(
    q: str = "",
    category: str = "",
    tag: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=items_store.PAGE_SIZE_MAX),
    sort: str = "updated_at",
    order: str = "desc",
    uid: int = Depends(current_user),
) -> dict:
    with closing(connect()) as conn:
        data = _item_call(items_store.list_items, conn, uid, q=q, category=category,
                          tag=tag, page=page, page_size=page_size,
                          sort=sort, order=order)
    data["items"] = [items_store.to_api(r) for r in data["items"]]
    return data


@app.post("/api/items")
def create_item(body: ItemIn, uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        res = _item_call(items_store.insert_batch, conn, uid, [body.model_dump()])
    if res["failed"]:
        raise HTTPException(status_code=400, detail=res["failed"][0]["reason"])
    return {"id": body.id, "item_version": 1}


@app.post("/api/items/batch")
def create_items(body: list[ItemIn], uid: int = Depends(current_user)) -> dict:
    """批量新增：逐条容错，返回每条失败原因（行号从 0 开始，与请求数组对齐）。"""
    if len(body) > items_store.BATCH_MAX:
        raise HTTPException(status_code=413,
                            detail=f"单批最多 {items_store.BATCH_MAX} 条")
    with closing(connect()) as conn:
        return _item_call(items_store.insert_batch, conn, uid,
                          [b.model_dump() for b in body])


@app.get("/api/items/{item_id}")
def get_item(item_id: str, uid: int = Depends(current_user)) -> dict:
    with closing(connect()) as conn:
        row = _item_call(items_store.get_item, conn, uid, item_id)
    return items_store.to_api(row)


@app.patch("/api/items/{item_id}")
def patch_item(item_id: str, body: ItemPatch, uid: int = Depends(current_user)) -> dict:
    changes = body.model_dump(exclude_unset=True, exclude={"item_version"})
    with closing(connect()) as conn:
        row = _item_call(items_store.patch_item, conn, uid, item_id,
                         body.item_version, changes)
    return items_store.to_api(row)


@app.delete("/api/items/{item_id}")
def delete_item(item_id: str, uid: int = Depends(current_user)) -> dict:
    """软删除：保留记录，便于同步与恢复。"""
    with closing(connect()) as conn:
        _item_call(items_store.soft_delete, conn, uid, item_id)
    return {"deleted": item_id}
