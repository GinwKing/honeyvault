"""金融口令的分布转换编码器（DTE）。

一句话概括：把"口令明文"映射成一个定长的十进制数字串（种子），并且这个映射是
**满射**的——任意数字串都能解出一个合法口令。这正是蜜罐加密的关键：
错误的密钥解出来的不是乱码，而是一个"看起来像真的"口令。

模型结构（n 阶马尔可夫 + 回退）：

    P(pw) = P(c0) * Π P(ci | c[i-n+1 : i])

- 首字符用"起始字分布"；
- 后续字符用长度为 n-1 的上下文转移分布；
- 上下文样本数不足 min_ctx_count 时，回退到 0 阶（字符总体频率）分布，
  两侧（编码/解码）使用完全相同的回退规则，保证 decode(encode(m)) == m。

编码方式（IS-DTE 的逐符号形式）：

    对每个字符，取它对应区间的累积分布 [lo, hi)，在 (lo, hi] 内均匀取一个整数 m，
    把 m 固定宽度 w 位十进制写出。种子 = m0|m1|...|m(L-1)。

    解码时给定 m，二分查找它落在哪个字符的累计区间即可。

区间分辨率：SCALE = 10^w - 1。加一平滑保证最小概率 p >= 1/(N+|A|)，
对应区间宽度约为 p*SCALE，w=8 时远大于 1，不会出现空区间。
"""
from __future__ import annotations

import bisect
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

import hashlib

DEFAULT_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ!@#$%"


class MarkovModel:
    """金融口令的概率模型 + 编解码器。"""

    def __init__(
        self,
        order: int,
        alphabet: str,
        start_counts: Dict[str, int],
        trans: Dict[str, Dict[str, int]],
        order0: Dict[str, int],
        length_counts: Dict[int, int],
        min_ctx_count: int = 5,
        seed_width: int = 8,
    ):
        self.order = order
        self.alphabet = alphabet
        self.start_counts = start_counts
        self.trans = trans
        self.order0 = order0
        self.length_counts = length_counts
        self.min_ctx_count = min_ctx_count
        self.seed_width = seed_width

        self.scale = 10 ** seed_width - 1
        self._idx = {c: i for i, c in enumerate(alphabet)}
        self._alphabet_size = len(alphabet)
        self._rng = random.Random()

        # 累积分布的整数化缓存，键为上下文（"" 表示起始分布）
        self._cum_cache: Dict[str, List[int]] = {}

    # ------------------------------------------------------------ 构建

    @classmethod
    def build(
        cls,
        corpus: Dict[str, int],
        order: int = 4,
        alphabet: str = DEFAULT_ALPHABET,
        min_ctx_count: int = 5,
        seed_width: int = 8,
    ) -> "MarkovModel":
        """从 {口令: 出现次数} 语料构建模型。"""
        start: Dict[str, int] = defaultdict(int)
        trans: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        order0: Dict[str, int] = defaultdict(int)
        lengths: Dict[int, int] = defaultdict(int)
        ctx_total: Dict[str, int] = defaultdict(int)

        ctx_len = order - 1
        for pwd, cnt in corpus.items():
            if not pwd:
                continue
            lengths[len(pwd)] += cnt
            for i, ch in enumerate(pwd):
                if i == 0:
                    start[ch] += cnt
                if ctx_len > 0 and i >= ctx_len:
                    ctx = pwd[i - ctx_len:i]
                    trans[ctx][ch] += cnt
                    ctx_total[ctx] += cnt
                order0[ch] += cnt

        # 剪枝：样本过少的上下文无统计意义，删掉后编码/解码统一走回退
        trans = {
            ctx: dict(chs)
            for ctx, chs in trans.items()
            if ctx_total[ctx] >= min_ctx_count
        }
        # 补全：所有字符都要有条目，否则加一平滑的归一化分母不一致
        for ch in alphabet:
            order0.setdefault(ch, 0)
            start.setdefault(ch, 0)

        return cls(
            order=order,
            alphabet=alphabet,
            start_counts=dict(start),
            trans=trans,
            order0=dict(order0),
            length_counts=dict(lengths),
            min_ctx_count=min_ctx_count,
            seed_width=seed_width,
        )

    # ------------------------------------------------------------ 概率

    def _counts_for(self, ctx: str) -> Sequence[int]:
        """返回与 alphabet 对齐的计数字典。ctx == "" 表示起始分布。"""
        if ctx == "":
            src = self.start_counts
        else:
            src = self.trans.get(ctx) or self.order0
        return [src.get(ch, 0) for ch in self.alphabet]

    def _cum(self, ctx: str) -> List[int]:
        """整数化的累积分布，长度 |A|+1，末元素恒为 scale。"""
        cached = self._cum_cache.get(ctx)
        if cached is not None:
            return cached

        counts = self._counts_for(ctx)
        total = sum(counts) + self._alphabet_size  # 加一平滑：分子分母同时 +1
        cum = [0] * (self._alphabet_size + 1)
        acc = 0.0
        for i, c in enumerate(counts):
            acc += (c + 1) / total
            cum[i + 1] = int(acc * self.scale)
        cum[-1] = self.scale  # 消除浮点累加误差
        # 保证严格递增（空区间会让编码/解码不一致）。
        # scale = 10^8 且最小概率 >= 1e-6，正常不会触发；这里只做安全兜底。
        for i in range(1, len(cum) - 1):
            if cum[i] <= cum[i - 1]:
                cum[i] = cum[i - 1] + 1
            if cum[i] >= self.scale:
                cum[i] = self.scale - 1
        self._cum_cache[ctx] = cum
        return cum

    def prob(self, msg: str) -> float:
        """按模型估计消息概率（简单实现，用于实验对比）。"""
        if not msg:
            return 0.0
        ctx_len = self.order - 1
        p = 1.0
        for i, ch in enumerate(msg):
            if ch not in self._idx:
                return 0.0
            ctx = msg[i - ctx_len:i] if (ctx_len > 0 and i >= ctx_len) else ""
            counts = self._counts_for(ctx)
            total = sum(counts) + self._alphabet_size
            p *= (counts[self._idx[ch]] + 1) / total
        return p

    # ------------------------------------------------------------ 编码 / 解码

    def encode(self, msg: str) -> str:
        """明文 -> 十进制种子串（长度 = len(msg) * seed_width）。"""
        if not msg:
            return ""
        ctx_len = self.order - 1
        out: List[str] = []
        for i, ch in enumerate(msg):
            k = self._idx.get(ch)
            if k is None:
                raise ValueError(f"字符 {ch!r} 不在模型字符表中")
            ctx = msg[i - ctx_len:i] if (ctx_len > 0 and i >= ctx_len) else ""
            cum = self._cum(ctx)
            lo, hi = cum[k], cum[k + 1]
            if hi - lo >= 1:
                m = self._rng.randint(lo + 1, hi)
            else:  # 极端窄区间兜底（w 足够大时不会发生）
                m = min(hi, self.scale)
                if m <= 0:
                    m = 1
            out.append(f"{m:0{self.seed_width}d}")
        return "".join(out)

    def decode(self, seed: str) -> str:
        """十进制种子串 -> 明文（任意种子都会得到合法口令）。"""
        w = self.seed_width
        if len(seed) % w != 0:
            # 长度不是整数块时，截断尾部；错误密钥下也会走到这里，属正常路径
            seed = seed[: len(seed) - (len(seed) % w)]
        ctx_len = self.order - 1
        chars: List[str] = []
        for i in range(0, len(seed), w):
            m = int(seed[i:i + w])
            if m <= 0:
                m = 1
            # 与 encode 严格对称：不足 ctx_len 个字符时一律用起始分布
            ctx = "".join(chars[-ctx_len:]) if len(chars) >= ctx_len else ""
            cum = self._cum(ctx)
            k = bisect.bisect_left(cum, m) - 1
            k = max(0, min(k, self._alphabet_size - 1))
            chars.append(self.alphabet[k])
        return "".join(chars)

    # ------------------------------------------------------------ 采样

    def sample(self, length: int | None = None) -> str:
        """按模型分布采样一个口令，用于生成诱饵主密码 / 演示数据。"""
        if length is None:
            length = self.sample_length()
        ctx_len = self.order - 1
        chars: List[str] = []
        for i in range(length):
            ctx = "".join(chars[-ctx_len:]) if len(chars) >= ctx_len else ""
            cum = self._cum(ctx)
            m = self._rng.randint(1, self.scale)
            k = bisect.bisect_left(cum, m) - 1
            k = max(0, min(k, self._alphabet_size - 1))
            chars.append(self.alphabet[k])
        return "".join(chars)

    def sample_length(self) -> int:
        if not self.length_counts:
            return 6
        items = list(self.length_counts.items())
        total = sum(c for _, c in items)
        r = self._rng.randint(1, total)
        acc = 0
        for length, c in items:
            acc += c
            if r <= acc:
                return length
        return items[-1][0]

    # ------------------------------------------------------------ 持久化

    def to_dict(self) -> dict:
        return {
            "order": self.order,
            "alphabet": self.alphabet,
            "start_counts": self.start_counts,
            "trans": self.trans,
            "order0": self.order0,
            "length_counts": {str(k): v for k, v in self.length_counts.items()},
            "min_ctx_count": self.min_ctx_count,
            "seed_width": self.seed_width,
        }

    def save(self, path: Path | str) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path | str) -> "MarkovModel":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            order=data["order"],
            alphabet=data["alphabet"],
            start_counts=data["start_counts"],
            trans=data["trans"],
            order0=data["order0"],
            length_counts={int(k): v for k, v in data["length_counts"].items()},
            min_ctx_count=data.get("min_ctx_count", 5),
            seed_width=data.get("seed_width", 8),
        )

    def fingerprint(self) -> str:
        """模型指纹，用于防止双端使用不同模型导致解不出来。"""
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
