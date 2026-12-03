"""领域模型：模拟凭证条目 + 分类 + 标签。

与旧的 `vault.Credential` 的区别：
    Credential  扁平 5 字段，谁都能往里塞真实银行卡号；
    Item        强制分类、标签白名单、只允许后四位、必须标记 simulated，
                并把"是不是模拟数据"变成**构造时就成立**的不变量。

本模块不依赖 GUI / 网络，纯数据与校验，便于单测与复用。
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Sequence

from .guard import ComplianceError, assert_no_full_pan

# ---------------------------------------------------------------- 分类

#: 金融场景的 8 个分类。新增分类必须同时补 UI 侧栏与统计口径。
CATEGORIES: Dict[str, str] = {
    "bank": "银行卡",
    "credit": "信用卡",
    "payment": "第三方支付",
    "securities": "证券",
    "fund": "基金",
    "insurance": "保险",
    "loan": "信贷",
    "corporate": "对公",
}

#: 标签分组。标签只允许从字典取值——自由文本会让筛选与统计同时失效。
TAG_GROUPS: Dict[str, List[str]] = {
    "场景": ["工资卡", "日常消费", "理财", "还款", "境外", "备用金", "打新", "定投"],
    "状态": ["启用", "归档", "待核验"],
    "来源": ["生成", "导入", "手工"],
    "风险": ["risk:unknown"],          # 第二阶段占位，本阶段不计算
}

ALLOWED_TAGS = {t for group in TAG_GROUPS.values() for t in group}

#: 条目的来源。demo 与 generated 都要带"示例"标识，避免被误当真实数据。
SOURCES = ("generated", "imported", "manual", "demo")

MAX_TAGS = 8

_TAIL_RE = re.compile(r"^\d{4}$")


class ItemError(ValueError):
    """条目字段不合法（不是合规问题，是参数问题）。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- 条目


@dataclass
class Item:
    """一条模拟凭证。

    `secret` 是**内存中的明文**（模拟口令），落盘前必须经 `item_crypto.seal`
    变成密文；任何序列化方法（`envelope` / `to_json`）都不会输出它。
    """

    category: str
    institution: str
    username: str
    secret: str
    tags: List[str] = field(default_factory=list)
    account_tail: str = "0000"
    note: str = ""
    fmt: str = "pin6"                 # pin6 / alnum，膨胀层按此分池
    source: str = "manual"
    simulated: int = 1
    strength: int = 3
    id: str = ""
    created_at: str = ""
    updated_at: str = ""
    item_version: int = 1
    deleted: int = 0

    def __post_init__(self) -> None:
        self.id = self.id or str(uuid.uuid4())
        self.created_at = self.created_at or _now()
        self.updated_at = self.updated_at or self.created_at
        self.validate()

    # ------------------------------------------------------------ 校验

    def validate(self) -> None:
        if self.category not in CATEGORIES:
            raise ItemError(f"未知分类 {self.category!r}，可选：{', '.join(CATEGORIES)}")
        if self.source not in SOURCES:
            raise ItemError(f"未知来源 {self.source!r}，可选：{', '.join(SOURCES)}")
        if self.simulated != 1:
            raise ItemError("本阶段只接受模拟数据：simulated 必须为 1")
        if len(self.tags) > MAX_TAGS:
            raise ItemError(f"标签最多 {MAX_TAGS} 个，当前 {len(self.tags)} 个")
        unknown = [t for t in self.tags if t not in ALLOWED_TAGS]
        if unknown:
            raise ItemError(f"标签不在字典里：{unknown}")
        if not self.institution.strip():
            raise ItemError("机构不能为空")
        if not self.username.strip():
            raise ItemError("用户名不能为空")
        if not self.secret:
            raise ItemError("口令不能为空")
        if not _TAIL_RE.match(self.account_tail):
            raise ItemError("account_tail 必须是 4 位数字（只保留后四位）")

        # 合规硬闸：机构、用户名、备注、口令里都不允许出现完整卡号
        for field_name in ("institution", "username", "note", "secret"):
            try:
                assert_no_full_pan(getattr(self, field_name), where=field_name)
            except ComplianceError:
                raise

    # ------------------------------------------------------------ 输出

    def envelope(self) -> Dict[str, object]:
        """检索信封：可以过网 / 落服务端的部分，**不含 secret**。"""
        return {
            "id": self.id,
            "category": self.category,
            "tags": list(self.tags),
            "institution": self.institution,
            "account_tail": self.account_tail,
            "username": self.username,
            "fmt": self.fmt,
            "source": self.source,
            "simulated": self.simulated,
            "strength": self.strength,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "item_version": self.item_version,
            "deleted": self.deleted,
        }

    def searchable(self) -> str:
        """客户端关键字匹配用；不含 note / secret（备注可能混入敏感信息）。"""
        return " ".join([self.institution, self.username, self.category,
                         CATEGORIES.get(self.category, ""), *self.tags]).lower()

    def touch(self) -> None:
        self.updated_at = _now()
        self.item_version += 1


def tags_for_source(source: str) -> List[str]:
    """来源 → 默认标签，保证 UI 上"来源"这一维永远可见。"""
    label = {"generated": "生成", "imported": "导入",
             "manual": "手工", "demo": "生成"}.get(source, "手工")
    return [label, "启用"]


def normalize_tags(tags: Optional[Sequence[str]]) -> List[str]:
    """去重、保序、丢弃空值；不合法值留给 validate 报错，不静默吞掉。"""
    out: List[str] = []
    for t in tags or ():
        t = (t or "").strip()
        if t and t not in out:
            out.append(t)
    return out
