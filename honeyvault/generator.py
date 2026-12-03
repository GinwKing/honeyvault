"""模拟凭证生成器。

设计目标（也是验收项）：
    1. **可复现**：同一个 seed 两次生成的结果逐字节相同，答辩演示与单测都靠它；
    2. **像真的**：机构、用户名、口令形态与金融场景一致，但不含任何真实卡号；
    3. **可配置**：条数、分类、形态配比、标签预设都由参数决定，不是写死的 24 条。

口令规则说明：生成的是"看起来合理的测试口令"，不是"高强度口令"。
蜜罐场景要的正是"像用户自己设的"——所以允许姓名+年份这类弱口令，
这也是本系统演示的重点（弱口令 + 物理膨胀，而不是教人设强密码）。
"""
from __future__ import annotations

import random
import uuid
from typing import Dict, List, Optional, Sequence

from .model import CATEGORIES, Item, ItemError, normalize_tags, tags_for_source

#: 机构池。全部为公开机构名称的**演示用组合**，不构成任何真实账户。
INSTITUTIONS: Dict[str, List[str]] = {
    "bank": ["工商银行", "建设银行", "农业银行", "中国银行", "招商银行", "邮储银行"],
    "credit": ["招商信用卡", "中信信用卡", "浦发信用卡", "广发信用卡"],
    "payment": ["支付宝", "微信支付", "云闪付", "京东支付"],
    "securities": ["中信证券", "华泰证券", "国泰君安", "东方财富"],
    "fund": ["天天基金", "蚂蚁基金", "招商基金"],
    "insurance": ["中国人保", "平安保险", "太平洋保险"],
    "loan": ["招联金融", "中银消费金融", "马上消费"],
    "corporate": ["企业网银", "对公票据", "企业手机银行"],
}

#: 每个分类更贴切的场景标签（生成时随机取 1 个）
CATEGORY_TAGS: Dict[str, List[str]] = {
    "bank": ["工资卡", "备用金", "日常消费"],
    "credit": ["还款", "境外"],
    "payment": ["日常消费", "境外"],
    "securities": ["打新", "理财"],
    "fund": ["定投", "理财"],
    "insurance": ["备用金"],
    "loan": ["还款"],
    "corporate": ["备用金"],
}

_SURNAMES = ["zhang", "wang", "li", "liu", "chen", "yang", "zhao", "huang", "zhou", "wu"]
_GIVEN = ["wei", "fang", "min", "jing", "tao", "yan", "lei", "lin", "yu", "hao"]
_SYMBOLS = ["#", "@", "_", "!"]

#: 生成条目的 id 命名空间（uuid5），保证同 seed 可复现
_NS = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")

#: 明确避开的弱口令黑名单（这些在真实泄露库里排前列，演示时不该出现）
_PIN_BLACKLIST = {"000000", "111111", "123456", "654321", "666666", "888888",
                  "112233", "121212", "147258", "369369"}
#: 连号序列，用于拒绝"123456""456789"这类
_SEQUENCES = ("0123456789", "9876543210", "1234567890", "0987654321")


def _pin6(rnd: random.Random) -> str:
    """6 位数字口令：避免连号、全同、黑名单。"""
    for _ in range(64):
        if rnd.random() < 0.5:
            pw = "%06d" % rnd.randint(0, 999999)
        else:
            # 姓名生日型：19xx / 20xx + 月日，符合"用户自己设的"分布
            pw = "%04d%02d" % (rnd.randint(1960, 2005), rnd.randint(1, 12))
            pw = (pw + "%02d" % rnd.randint(1, 28))[-6:]
        if pw in _PIN_BLACKLIST:
            continue
        if len(set(pw)) <= 2:                     # 000123 这类
            continue
        if any(pw in seq for seq in _SEQUENCES):   # 123456 / 654321 这类
            continue
        return pw
    return "482913"


def _alnum(rnd: random.Random) -> str:
    """姓名拼音 + 年份 + 符号，8–12 位。"""
    name = rnd.choice(_SURNAMES) + rnd.choice(_GIVEN)
    year = rnd.randint(1975, 2004)
    if rnd.random() < 0.35:
        name = name.capitalize()
    pw = f"{name}{year}"
    if rnd.random() < 0.8:
        pw += rnd.choice(_SYMBOLS)
    if rnd.random() < 0.3:
        pw += str(rnd.randint(0, 99))
    return pw


def _username(rnd: random.Random, seq: int) -> str:
    style = rnd.random()
    if style < 0.35:
        return f"demo_user_{seq:03d}"
    if style < 0.65:
        return f"{rnd.choice(_SURNAMES)}{rnd.randint(1, 99)}"
    if style < 0.85:
        return f"{rnd.choice(_SURNAMES)}_{rnd.choice(_GIVEN)}"
    return f"test{rnd.randint(1000, 9999)}"


def _split(total: int, cats: Sequence[str]) -> Dict[str, int]:
    """把 total 尽量平均分给 cats，余数给前面的分类。"""
    base, rem = divmod(total, len(cats))
    return {c: base + (1 if i < rem else 0) for i, c in enumerate(cats)}


def generate(count: int = 24, *, categories: Optional[Sequence[str]] = None,
             tags: Optional[Sequence[str]] = None, fmt_mix: float = 0.75,
             seed: int = 7, source: str = "generated") -> List[Item]:
    """生成 count 条模拟凭证。

    Args:
        categories: 参与生成的分类，默认全部 8 类平均分配。
        tags:       附加到**每一条**的标签（在分类默认标签与来源标签之外）。
        fmt_mix:    PIN6 占比（0–1），其余为字母数字形态。膨胀层按形态分池，
                    这个比例会影响每池的候选规模。
        seed:       随机种子，同 seed 结果完全一致。
    """
    if count <= 0:
        return []
    if not 0.0 <= fmt_mix <= 1.0:
        raise ItemError("fmt_mix 必须在 0–1 之间")
    cats = list(categories or CATEGORIES.keys())
    for c in cats:
        if c not in CATEGORIES:
            raise ItemError(f"未知分类 {c!r}")
    # 标签合法性交给 Item.validate，这里不提前拦，保证错误信息只有一处
    extra = normalize_tags(tags)

    rnd = random.Random(seed)
    plan = _split(count, cats)
    out: List[Item] = []
    used_keys: set[tuple[str, str]] = set()
    seq = 0

    for cat in cats:
        for _ in range(plan[cat]):
            seq += 1
            institution = rnd.choice(INSTITUTIONS[cat])
            tail = "%04d" % rnd.randint(0, 9999)
            # 同一机构 + 同一后四位重复时重掷，避免"看起来是同一个账户"
            for _ in range(16):
                key = (institution, tail)
                if key not in used_keys:
                    break
                tail = "%04d" % rnd.randint(0, 9999)
            used_keys.add((institution, tail))

            fmt = "pin6" if rnd.random() < fmt_mix else "alnum"
            secret = _pin6(rnd) if fmt == "pin6" else _alnum(rnd)
            item_tags = list(dict.fromkeys(
                [rnd.choice(CATEGORY_TAGS[cat])] + tags_for_source(source) + extra))

            # id 由 seed + 序号确定：同 seed 得到同一批 id，重复导入天然幂等
            fixed_id = str(uuid.uuid5(_NS, f"honeyvault:{seed}:{seq}"))
            out.append(Item(
                id=fixed_id,
                category=cat,
                institution=institution,
                username=_username(rnd, seq),
                secret=secret,
                tags=item_tags,
                account_tail=tail,
                note=f"{CATEGORIES[cat]}测试样本",
                fmt=fmt,
                source=source,
                strength=2 if fmt == "pin6" else 3,
            ))
    return out
