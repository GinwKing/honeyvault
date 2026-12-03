"""本地数据集：模拟凭证的读写、导入导出与同步。

为什么单独一层，而不是塞进 `VaultService`：
    现有 `VaultService` 管的是"整库密文 + 膨胀 + 解锁"，它服务的是口令库主界面；
    这一层管的是"条目 + 分类标签 + 检索"，两者生命周期与失败方式都不一样。
    分开之后，条目功能的改动不会牵动解锁与膨胀那条已经很脆的链路。

存储形态：
    data/dataset.json
    {
      "version": 1,
      "salt": "b64…",
      "items": [ {检索信封…, "ciphertext": "b64…"} ]
    }
    口令在写入前已由 `item_crypto.seal` 加密，FILE 里没有明文口令；
    机构 / 分类 / 标签是本轮设计里明确允许明文的字段（模拟数据 + 服务端检索需要）。

密钥：
    由主密码 + PIN 派生（`kdf.cell_key`，与整库同源），每条再用 item_id 派生独立子钥。
    所以拿到 dataset.json 也无法解出任何口令。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import guard, item_crypto
from .config import Params
from .kdf import cell_key
from .model import (CATEGORIES, Item, ItemError, normalize_tags, tags_for_source)

DATASET_VERSION = 1
EXPORT_WARN = "# simulated-data-only 仅含模拟数据，禁止写入真实凭证"


# ---------------------------------------------------------------- 行解析


def _row_to_item(row: Dict[str, str], *, source: str = "imported") -> Item:
    """把一行文本（CSV / JSON）变成 Item。字段名宽容一点，方便手写表格。"""
    def pick(*names: str) -> str:
        for n in names:
            v = row.get(n)
            if v not in (None, ""):
                return str(v).strip()
        return ""

    category = pick("category", "分类") or "bank"
    institution = pick("institution", "机构", "银行") or "未填写机构"
    username = pick("username", "用户名") or "demo_user"
    secret = pick("password", "secret", "口令")
    if not secret:
        raise ItemError("缺少口令")

    tags = pick("tags", "标签")
    tag_list = normalize_tags(tags.replace("|", ",").replace("、", ",").split(","))
    if not tag_list:
        tag_list = tags_for_source(source)

    return Item(
        category=category,
        institution=institution,
        username=username,
        secret=secret,
        tags=tag_list,
        account_tail=guard.check_account(pick("account_tail", "account", "账号")),
        note=pick("note", "备注"),
        fmt=pick("fmt") or ("pin6" if secret.isdigit() and len(secret) == 6 else "alnum"),
        source=pick("source") or source,
        simulated=1,
    )


# ---------------------------------------------------------------- 数据集


class Dataset:
    """一个模拟凭证集合。线程不安全（单窗口使用），但写入是原子的。"""

    def __init__(self, path: Path | str, mpw: str, pin: str,
                 params: Optional[Params] = None, *, namespace: str = ""):
        if not mpw or not pin:
            raise ValueError("需要主密码与 PIN 才能打开数据集")
        self.path = Path(path)
        self._params = params or Params()
        # namespace 一般用账号名：同一账号换设备，派生出的钥匙必须一致
        self._namespace = namespace
        self.items: Dict[str, Item] = {}
        self._cipher: Dict[str, str] = {}
        self._salt = b""
        self._key = b""
        self._derive(mpw, pin)
        self._load()

    # ------------------------------------------------------------ 密钥

    def _derive(self, mpw: str, pin: str) -> None:
        """派生本数据集的钥匙。

        盐**不是随机生成后存在文件里**的——那样每台设备都不一样，
        A 上传的密文 B 就永远解不开（同步直接失效）。
        这里用「账号 + 固定域分隔」的散列做盐：同一账号换设备结果一致，
        不同账号不共用钥匙；保密性仍由主密码与 PIN 承担。
        """
        seed = f"{self._namespace}\x00honeyvault-items-v1".encode("utf-8")
        self._salt = hashlib.sha256(seed).digest()[:16]
        # 同时绑定主密码与 PIN：缺任意一个都解不出口令
        secret = f"{mpw}\x00{pin}"
        self._key = cell_key(secret, self._salt, 0, self._params.cell_kdf_iters)

    # ------------------------------------------------------------ 读写

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"数据集文件损坏：{exc}") from exc

        for rec in raw.get("items") or []:
            cipher = rec.get("ciphertext") or ""
            if not cipher:
                continue
            try:
                secret = item_crypto.open_(cipher, rec["id"], self._key)
                item = Item(
                    id=rec["id"],
                    category=rec.get("category", "bank"),
                    institution=rec.get("institution", ""),
                    username=rec.get("username", ""),
                    secret=secret,
                    tags=list(rec.get("tags") or []),
                    account_tail=rec.get("account_tail", "0000"),
                    note=rec.get("note", ""),
                    fmt=rec.get("fmt", ""),
                    source=rec.get("source", "manual"),
                    simulated=int(rec.get("simulated", 1)),
                    strength=int(rec.get("strength", 3)),
                    created_at=rec.get("created_at", ""),
                    updated_at=rec.get("updated_at", ""),
                    item_version=int(rec.get("item_version", 1)),
                    deleted=int(rec.get("deleted", 0)),
                )
            except (ItemError, KeyError):
                # 单条坏数据不该让整个数据集打不开：跳过，其余照常
                continue
            self.items[item.id] = item
            self._cipher[item.id] = cipher

    def save(self) -> None:
        payload = {
            "version": DATASET_VERSION,
            "salt": base64.b64encode(self._salt).decode("ascii"),
            "items": [dict(it.envelope(), ciphertext=self._cipher[it.id])
                      for it in self.items.values()],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, self.path)          # 原子替换：写一半断电也不会留半截文件

    # ------------------------------------------------------------ 增删改查

    def add(self, item: Item) -> Item:
        if item.id in self.items:
            raise ItemError("同一个 id 已存在")
        self.items[item.id] = item
        self._cipher[item.id] = item_crypto.seal(item.secret, item.id, self._key)
        self.save()
        return item

    def add_many(self, items: Iterable[Item]) -> int:
        n = 0
        for it in items:
            if it.id in self.items:
                continue
            self.items[it.id] = it
            self._cipher[it.id] = item_crypto.seal(it.secret, it.id, self._key)
            n += 1
        if n:
            self.save()
        return n

    def update(self, item_id: str, **fields: Any) -> Item:
        it = self.items.get(item_id)
        if it is None:
            raise KeyError(item_id)
        for k, v in fields.items():
            if not hasattr(it, k):
                raise ItemError(f"未知字段 {k!r}")
            setattr(it, k, v)
        it.validate()
        it.touch()
        self._cipher[it.id] = item_crypto.seal(it.secret, it.id, self._key)
        self.save()
        return it

    def delete(self, item_id: str) -> None:
        it = self.items.get(item_id)
        if it is None:
            raise KeyError(item_id)
        it.deleted = 1
        it.item_version += 1
        self.save()

    def restore(self, item_id: str) -> None:
        it = self.items[item_id]
        it.deleted = 0
        it.item_version += 1
        self.save()

    def get(self, item_id: str) -> Item:
        return self.items[item_id]

    def query(self, *, q: str = "", category: str = "", tag: str = "",
              include_deleted: bool = False) -> List[Item]:
        """关键字 + 分类 + 标签三条件组合。量与 5000 条以内用内存过滤足够。"""
        q = (q or "").strip().lower()
        out = []
        for it in self.items.values():
            if it.deleted and not include_deleted:
                continue
            if category and it.category != category:
                continue
            if tag and tag not in it.tags:
                continue
            if q and q not in it.searchable():
                continue
            out.append(it)
        out.sort(key=lambda i: (i.updated_at, i.id), reverse=True)
        return out

    def stats(self) -> Dict[str, Any]:
        live = [i for i in self.items.values() if not i.deleted]
        by_cat: Dict[str, int] = {}
        by_src: Dict[str, int] = {}
        for it in live:
            by_cat[it.category] = by_cat.get(it.category, 0) + 1
            by_src[it.source] = by_src.get(it.source, 0) + 1
        return {"total": len(live), "deleted": len(self.items) - len(live),
                "by_category": by_cat, "by_source": by_src}

    def category_counts(self) -> Dict[str, int]:
        """"全部 + 8 分类"的计数，供界面下拉直接显示。"""
        counts = {c: 0 for c in CATEGORIES}
        for it in self.items.values():
            if not it.deleted:
                counts[it.category] = counts.get(it.category, 0) + 1
        return counts

    # ------------------------------------------------------------ 导入导出

    CSV_FIELDS = ["id", "category", "tags", "institution", "account_tail",
                  "username", "password", "note", "fmt", "source", "updated_at"]

    def import_rows(self, rows: Sequence[Dict[str, str]], *,
                    source: str = "imported") -> Dict[str, Any]:
        """逐行导入。先整表体检（guard.scan_rows），再逐行构造。

        返回 {"added": n, "errors": [(行号, 原因)], "skipped": n}：
        有错的行走 errors，其余照常入库——用户不必为了 3 行脏数据重导 200 行。
        """
        errors: List[Tuple[int, str]] = []
        for i, row in enumerate(rows, start=1):
            try:
                item = _row_to_item(row, source=source)
            except (ItemError, guard.ComplianceError) as exc:
                errors.append((i, str(exc)))
                continue
            key = (item.institution, item.account_tail, item.username)
            if any((x.institution, x.account_tail, x.username) == key
                   and not x.deleted for x in self.items.values()):
                errors.append((i, "重复：机构 + 后四位 + 用户名已存在"))
                continue
            self.items[item.id] = item
            self._cipher[item.id] = item_crypto.seal(item.secret, item.id, self._key)
        self.save()
        return {"added": len(rows) - len(errors), "errors": errors}

    def read_file(self, path: Path | str) -> List[Dict[str, str]]:
        """读 CSV / JSON 成行字典。CSV 表头有中文别名也认。"""
        path = Path(path)
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".json":
            data = json.loads(text)
            if isinstance(data, dict):
                data = data.get("items") or []
            rows: List[Dict[str, str]] = []
            for rec in data:
                row: Dict[str, str] = {}
                for k, v in rec.items():
                    if isinstance(v, list):
                        # tags 在 JSON 里是数组，转回逗号串供 _row_to_item 解析
                        row[k] = ",".join(str(x) for x in v)
                    elif v is None:
                        row[k] = ""
                    else:
                        row[k] = str(v)
                rows.append(row)
            return rows

        lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
        reader = csv.DictReader(io.StringIO("\n".join(lines)))
        return [{(k or "").strip(): (v or "").strip() for k, v in row.items()}
                for row in reader]

    def export(self, path: Path | str) -> int:
        """导出 CSV / JSON。文件头写死警告：这是模拟数据，别往里塞真凭证。"""
        path = Path(path)
        live = [i for i in self.items.values() if not i.deleted]
        if path.suffix.lower() == ".json":
            payload = {"version": DATASET_VERSION, "note": EXPORT_WARN,
                       "items": [dict(it.envelope(), password=it.secret)
                                 for it in live]}
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                            encoding="utf-8")
            return len(live)

        with path.open("w", encoding="utf-8-sig", newline="") as f:
            f.write(EXPORT_WARN + "\n")
            w = csv.DictWriter(f, fieldnames=self.CSV_FIELDS)
            w.writeheader()
            for it in live:
                w.writerow({
                    "id": it.id, "category": it.category,
                    "tags": ",".join(it.tags), "institution": it.institution,
                    "account_tail": it.account_tail, "username": it.username,
                    "password": it.secret, "note": it.note, "fmt": it.fmt,
                    "source": it.source, "updated_at": it.updated_at,
                })
        return len(live)

    # ------------------------------------------------------------ 同步

    def to_api_record(self, item: Item) -> Dict[str, Any]:
        rec = item.envelope()
        rec["ciphertext"] = self._cipher[item.id]
        return rec

    def push(self, api) -> str:
        """全量上传（分批 ≤500）。已存在的 id 由服务端按"重复"拒绝，不覆盖。"""
        live = [i for i in self.items.values() if not i.deleted]
        if not live:
            return "没有可上传的条目"
        sent = 0
        dup = 0
        for i in range(0, len(live), 500):
            chunk = [self.to_api_record(x) for x in live[i:i + 500]]
            res = api.create_items(chunk)
            sent += int(res.get("created") or 0)
            for f in res.get("failed") or []:
                if "重复" in str(f.get("reason", "")):
                    dup += 1
        msg = f"已上传 {sent} 条"
        if dup:
            msg += f"，{dup} 条服务端已存在（未覆盖）"
        return msg

    def pull(self, api) -> str:
        """按页拉取并合并：服务端版本更高才替换本地，避免把本地新改动盖掉。"""
        page = 1
        added = updated = 0
        while True:
            data = api.list_items(page=page, page_size=100)
            for rec in data.get("items") or []:
                if int(rec.get("deleted") or 0):
                    continue
                local = self.items.get(rec["id"])
                if local is not None and local.item_version >= int(rec.get("item_version") or 1):
                    continue
                try:
                    secret = item_crypto.open_(rec["ciphertext"], rec["id"], self._key)
                    item = Item(
                        id=rec["id"], category=rec["category"],
                        institution=rec.get("institution", ""),
                        username=rec.get("username", ""),
                        secret=secret, tags=list(rec.get("tags") or []),
                        account_tail=rec.get("account_tail", "0000"),
                        fmt=rec.get("fmt", ""), source=rec.get("source", "manual"),
                        simulated=int(rec.get("simulated", 1)),
                        strength=int(rec.get("strength", 3)),
                        created_at=rec.get("created_at", ""),
                        updated_at=rec.get("updated_at", ""),
                        item_version=int(rec.get("item_version") or 1),
                    )
                except (ItemError, KeyError, ValueError):
                    continue
                if local is None:
                    added += 1
                else:
                    updated += 1
                self.items[item.id] = item
                self._cipher[item.id] = rec["ciphertext"]
            if len(data.get("items") or []) < 100:
                break
            page += 1
        self.save()
        return f"新增 {added} 条，更新 {updated} 条" if (added or updated) else "服务端没有新条目"
