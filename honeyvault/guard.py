"""合规守卫：让"真实凭证"进不来的那一道闸。

为什么不是提示语，而是代码：
    这套系统的定位是**模拟/测试数据**。只要有一条真实卡号能被录入、被导入、
    被上传，整个"数据里只有假凭证"的前提就破了。靠文档提醒靠不住，
    所以校验写在这里，录入、导入、同步三条路都必须过它。

两类检查：
    1. 完整卡号（13–19 位数字，允许空格/短横线分隔），且 Luhn 通过 → 拒绝；
    2. 口令字段出现完整卡号形态 → 拒绝（口令不该是卡号）。
"""
from __future__ import annotations

import re
from typing import Iterable, List, Tuple

#: 13–19 位连续数字，允许 4 位一组的分隔
_PAN_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_DIGITS = re.compile(r"\D")


class ComplianceError(ValueError):
    """输入疑似真实凭证，被拒绝。"""


def luhn_ok(digits: str) -> bool:
    """银行卡号校验位。真实卡号几乎都通过，这是识别"真卡号"的低成本信号。"""
    seq = [int(c) for c in digits if c.isdigit()]
    if len(seq) < 13 or len(seq) > 19:
        return False
    total = 0
    for i, n in enumerate(reversed(seq)):
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def find_full_pans(text: str) -> List[str]:
    """返回文本中所有"像完整卡号"的串（去分隔符后 13–19 位且 Luhn 通过）。"""
    if not text:
        return []
    found: List[str] = []
    for m in _PAN_RE.finditer(text):
        digits = _DIGITS.sub("", m.group(0))
        if not 13 <= len(digits) <= 19:
            continue
        # 两条触发条件：Luhn 通过（几乎必然是卡号），或长度 ≥16（凭证数据里
        # 没有合法理由出现这么长的数字串——宁可误拦，不可放过）。
        if luhn_ok(digits) or len(digits) >= 16:
            found.append(digits)
    return found


def assert_no_full_pan(text: str, *, where: str = "文本") -> None:
    pans = find_full_pans(text)
    if pans:
        masked = ", ".join(p[:4] + "****" + p[-4:] for p in pans)
        raise ComplianceError(
            f"{where}中出现疑似完整卡号（{masked}）。本系统只接受模拟数据，"
            f"账号请只保留后四位。")


def check_account(account: str) -> str:
    """把用户输入的账号收敛成"后四位"。

    允许：``4821``、``**** 4821``、``**** **** 4821``
    拒绝：任何 13 位以上且 Luhn 通过的完整卡号
    """
    account = (account or "").strip()
    assert_no_full_pan(account, where="账号")
    digits = _DIGITS.sub("", account)
    if len(digits) >= 13:
        # 没通过 Luhn 也不能放行：13 位以上数字本身就不该出现在模拟数据里
        raise ComplianceError(
            "账号超过 12 位。模拟数据只保留后四位，请勿录入真实卡号／账户号。")
    return digits[-4:].rjust(4, "0") if digits else "0000"


def scan_rows(rows: Iterable[dict]) -> List[Tuple[int, str]]:
    """批量导入的逐行体检。

    返回 ``[(行号, 原因), ...]``，行号从 1 开始（与用户在 Excel 里看到的一致）。
    只做"能明确判定"的检查，其余交给字段校验，避免假阳性把正常数据拦掉。
    """
    errors: List[Tuple[int, str]] = []
    for i, row in enumerate(rows, start=1):
        for key, value in row.items():
            text = value if isinstance(value, str) else str(value or "")
            if find_full_pans(text):
                errors.append((i, f"{key} 含完整卡号"))
                break
        else:
            account = str(row.get("account") or "")
            digits = _DIGITS.sub("", account)
            if len(digits) > 12:
                errors.append((i, "account 超过 12 位"))
    return errors
