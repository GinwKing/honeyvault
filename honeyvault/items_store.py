"""服务端条目存储：条目级密文记录的持久化与查询。

边界（写在最前面，因为它是本模块唯一重要的事）：
    服务端只存 **密文 + 检索信封**，不持有任何解密能力。
    `ciphertext` 对它是不透明字符串；能读到的明文字段仅有
    category / tags / institution / account_tail / username / fmt / source，
    且全部要求 simulated=1（模拟数据）。

并发策略：不用行锁，用 `item_version` 乐观锁。
    客户端提交时带上自己看到的版本，与库中不一致就返回 409；
    这样两个人同时改同一条不会互相覆盖，界面也能给出"覆盖/对比/取消"三选。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .model import ALLOWED_TAGS, CATEGORIES, MAX_TAGS, SOURCES

PAGE_SIZE_MAX = 100
BATCH_MAX = 500

SORTABLE = {"updated_at", "created_at", "institution", "category", "item_version"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id            TEXT PRIMARY KEY,
  user_id       INTEGER NOT NULL,
  category      TEXT NOT NULL,
  tags          TEXT NOT NULL DEFAULT '',
  institution   TEXT NOT NULL,
  account_tail  TEXT NOT NULL DEFAULT '',
  username      TEXT NOT NULL DEFAULT '',
  ciphertext    TEXT NOT NULL,
  fmt           TEXT NOT NULL DEFAULT '',
  source        TEXT NOT NULL DEFAULT 'manual',
  simulated     INTEGER NOT NULL DEFAULT 1,
  strength      INTEGER NOT NULL DEFAULT 3,
  item_version  INTEGER NOT NULL DEFAULT 1,
  deleted       INTEGER NOT NULL DEFAULT 0,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_user
  ON items(user_id, deleted, category, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_tags ON items(user_id, tags);
"""

FIELDS = ("id", "category", "tags", "institution", "account_tail", "username",
          "ciphertext", "fmt", "source", "simulated", "strength",
          "item_version", "deleted", "created_at", "updated_at")


class StoreError(ValueError):
    """参数或状态不合法（用 400 返回）。"""


class NotFound(LookupError):
    """条目不存在或不属于该用户（用 404 返回）。"""


class Conflict(RuntimeError):
    """版本冲突（用 409 返回）。"""

    def __init__(self, server_version: int):
        super().__init__(f"版本冲突：服务端为 {server_version}")
        self.server_version = server_version


# ---------------------------------------------------------------- 连接


def connect(path: Path | str) -> sqlite3.Connection:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    ensure_schema(con)
    return con


def ensure_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    con.commit()


# ---------------------------------------------------------------- 校验


def _tags_to_text(tags: Iterable[str]) -> str:
    out: List[str] = []
    for t in tags:
        t = (t or "").strip()
        if t and t not in out:
            out.append(t)
    if len(out) > MAX_TAGS:
        raise StoreError(f"标签最多 {MAX_TAGS} 个")
    bad = [t for t in out if t not in ALLOWED_TAGS]
    if bad:
        raise StoreError(f"标签不在字典里：{bad}")
    return ",".join(out)


def _text_to_tags(text: str) -> List[str]:
    return [t for t in (text or "").split(",") if t]


def _validate(rec: Dict[str, Any]) -> Dict[str, Any]:
    """把一条待写入记录规范化并校验。校验失败抛 StoreError 且不落库。"""
    cat = str(rec.get("category") or "")
    if cat not in CATEGORIES:
        raise StoreError(f"未知分类 {cat!r}")
    source = str(rec.get("source") or "manual")
    if source not in SOURCES:
        raise StoreError(f"未知来源 {source!r}")
    if int(rec.get("simulated", 1)) != 1:
        raise StoreError("只接受模拟数据（simulated 必须为 1）")
    cipher = str(rec.get("ciphertext") or "")
    if not cipher:
        raise StoreError("ciphertext 不能为空")
    tail = str(rec.get("account_tail") or "")
    if tail and (not tail.isdigit() or len(tail) != 4):
        raise StoreError("account_tail 必须是 4 位数字")
    return {
        "id": str(rec.get("id") or ""),
        "category": cat,
        "tags": _tags_to_text(rec.get("tags") or []),
        "institution": str(rec.get("institution") or ""),
        "account_tail": tail,
        "username": str(rec.get("username") or ""),
        "ciphertext": cipher,
        "fmt": str(rec.get("fmt") or ""),
        "source": source,
        "simulated": 1,
        "strength": int(rec.get("strength") or 3),
        "created_at": str(rec.get("created_at") or ""),
        "updated_at": str(rec.get("updated_at") or ""),
    }


# ---------------------------------------------------------------- 写


def insert_batch(con: sqlite3.Connection, user_id: int,
                 records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """批量新增（单事务）。

    返回 ``{"created": n, "failed": [{"index": i, "reason": ...}]}``：
    逐条校验失败不影响其余条目，这样 200 条导入里 5 条异常不会全盘回滚。
    """
    if len(records) > BATCH_MAX:
        raise StoreError(f"单批最多 {BATCH_MAX} 条")
    created = 0
    failed: List[Dict[str, Any]] = []
    for i, rec in enumerate(records):
        try:
            norm = _validate(rec)
            if not norm["id"]:
                raise StoreError("缺少 id")
            con.execute(
                "INSERT INTO items (id, user_id, category, tags, institution, "
                "account_tail, username, ciphertext, fmt, source, simulated, "
                "strength, item_version, deleted, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,0,?,?)",
                (norm["id"], user_id, norm["category"], norm["tags"],
                 norm["institution"], norm["account_tail"], norm["username"],
                 norm["ciphertext"], norm["fmt"], norm["source"],
                 norm["simulated"], norm["strength"],
                 norm["created_at"], norm["updated_at"]))
            created += 1
        except sqlite3.IntegrityError:
            failed.append({"index": i, "reason": "id 重复"})
        except (StoreError, ValueError) as exc:
            failed.append({"index": i, "reason": str(exc)})
    con.commit()
    return {"created": created, "failed": failed}


def patch_item(con: sqlite3.Connection, user_id: int, item_id: str,
               expected_version: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    """按版本号更新。字段级局部更新，未提供的字段保持不变。"""
    row = con.execute(
        "SELECT * FROM items WHERE id=? AND user_id=? AND deleted=0",
        (item_id, user_id)).fetchone()
    if row is None:
        raise NotFound(item_id)
    if int(row["item_version"]) != int(expected_version):
        raise Conflict(int(row["item_version"]))

    allowed = {"category", "tags", "institution", "account_tail", "username",
               "ciphertext", "fmt", "source", "strength"}
    patch: Dict[str, Any] = {}
    for k, v in changes.items():
        if k not in allowed:
            raise StoreError(f"不允许修改字段 {k!r}")
        if k == "tags":
            patch["tags"] = _tags_to_text(v)
        elif k == "category":
            if v not in CATEGORIES:
                raise StoreError(f"未知分类 {v!r}")
            patch["category"] = v
        elif k == "source":
            if v not in SOURCES:
                raise StoreError(f"未知来源 {v!r}")
            patch["source"] = v
        elif k == "account_tail":
            if v and (not str(v).isdigit() or len(str(v)) != 4):
                raise StoreError("account_tail 必须是 4 位数字")
            patch["account_tail"] = v
        else:
            patch[k] = v

    if "ciphertext" in patch and not patch["ciphertext"]:
        raise StoreError("ciphertext 不能为空")

    patch["item_version"] = int(row["item_version"]) + 1
    sets = ", ".join(f"{k}=?" for k in patch)
    con.execute(f"UPDATE items SET {sets} WHERE id=? AND user_id=?",
                (*patch.values(), item_id, user_id))
    con.commit()
    return dict(con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())


def soft_delete(con: sqlite3.Connection, user_id: int, item_id: str) -> None:
    cur = con.execute(
        "UPDATE items SET deleted=1, item_version=item_version+1 "
        "WHERE id=? AND user_id=? AND deleted=0", (item_id, user_id))
    con.commit()
    if cur.rowcount == 0:
        raise NotFound(item_id)


def restore(con: sqlite3.Connection, user_id: int, item_id: str) -> None:
    cur = con.execute(
        "UPDATE items SET deleted=0, item_version=item_version+1 "
        "WHERE id=? AND user_id=?", (item_id, user_id))
    con.commit()
    if cur.rowcount == 0:
        raise NotFound(item_id)


# ---------------------------------------------------------------- 读


def _like(text: str) -> str:
    """转义 LIKE 通配符：用户输入里的 % 与 _ 不该当通配符用。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_items(con: sqlite3.Connection, user_id: int, *,
               q: str = "", category: str = "", tag: str = "",
               page: int = 1, page_size: int = 20,
               sort: str = "updated_at", order: str = "desc",
               include_deleted: bool = False) -> Dict[str, Any]:
    """分页查询。所有条件都是参数化的，排序字段走白名单。"""
    if category and category not in CATEGORIES:
        raise StoreError(f"未知分类 {category!r}")
    if sort not in SORTABLE:
        raise StoreError(f"排序字段只能是 {sorted(SORTABLE)}")
    order = "ASC" if str(order).lower() == "asc" else "DESC"
    page = max(1, int(page))
    page_size = min(max(1, int(page_size)), PAGE_SIZE_MAX)

    where = ["user_id=?"]
    args: List[Any] = [user_id]
    if not include_deleted:
        where.append("deleted=0")
    if category:
        where.append("category=?")
        args.append(category)
    if tag:
        if tag not in ALLOWED_TAGS:
            raise StoreError(f"标签不在字典里：{tag!r}")
        # tags 已存成 ",a,b,c," 形式语义等价：两边补逗号做精确匹配
        where.append("(',' || tags || ',') LIKE ?")
        args.append(f"%,{_like(tag)},%")
    if q:
        where.append("(institution LIKE ? ESCAPE '\\' OR username LIKE ? ESCAPE '\\' "
                     "OR tags LIKE ? ESCAPE '\\')")
        pat = f"%{_like(q)}%"
        args.extend([pat, pat, pat])

    clause = " AND ".join(where)
    total = con.execute(f"SELECT COUNT(*) AS n FROM items WHERE {clause}",
                        args).fetchone()["n"]
    rows = con.execute(
        f"SELECT * FROM items WHERE {clause} ORDER BY {sort} {order}, id "
        f"LIMIT ? OFFSET ?", (*args, page_size, (page - 1) * page_size)).fetchall()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [dict(r) for r in rows]}


def get_item(con: sqlite3.Connection, user_id: int, item_id: str) -> Dict[str, Any]:
    row = con.execute("SELECT * FROM items WHERE id=? AND user_id=?",
                      (item_id, user_id)).fetchone()
    if row is None:
        raise NotFound(item_id)
    return dict(row)


def stats(con: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    """面板与侧栏用的统计：分类分布 + 来源分布 + 近 7 天更新数。"""
    cats = con.execute(
        "SELECT category, COUNT(*) AS n FROM items "
        "WHERE user_id=? AND deleted=0 GROUP BY category ORDER BY n DESC",
        (user_id,)).fetchall()
    srcs = con.execute(
        "SELECT source, COUNT(*) AS n FROM items "
        "WHERE user_id=? AND deleted=0 GROUP BY source", (user_id,)).fetchall()
    total = con.execute(
        "SELECT COUNT(*) AS n FROM items WHERE user_id=? AND deleted=0",
        (user_id,)).fetchone()["n"]
    deleted = con.execute(
        "SELECT COUNT(*) AS n FROM items WHERE user_id=? AND deleted=1",
        (user_id,)).fetchone()["n"]
    return {"total": total, "deleted": deleted,
            "by_category": {r["category"]: r["n"] for r in cats},
            "by_source": {r["source"]: r["n"] for r in srcs}}


def to_api(row: Dict[str, Any]) -> Dict[str, Any]:
    """DB 行 → 接口响应：tags 变数组，去掉 user_id。"""
    out = dict(row)
    out["tags"] = _text_to_tags(out.get("tags") or "")
    out.pop("user_id", None)
    return out
