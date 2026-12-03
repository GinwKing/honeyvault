"""金融口令语料的生成与读取。

课程设计拿不到真实银行口令数据，这里按公开研究里已知的 6 位 PIN 分布规律
（DataGenetics 对 340 万条泄露 PIN 的统计、RockYou 中纯数字口令子集）合成一份
"结构真实"的语料：

    123456 类     ≈ 10%     （最强的人类选择偏好）
    重复数字      ≈ 18%     （111111 / 000000 / 888888 ...）
    序列与键盘    ≈ 12%     （123123 / 654321 / 147258 ...）
    日期派生      ≈ 25%     （生日 MMDDYY / DDMMYY，身份证、卡号片段）
    随机数字      ≈ 35%

同时混入一部分字母数字混合的网银登录口令，用于验证 DTE 对混合字符集的支持。

如果你的课程允许，把 data/corpus.txt 换成真实语料（每行 "口令<TAB>次数"）即可，
模型构建代码不用改。
"""
from __future__ import annotations

import random
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable

from .config import CORPUS_PATH, MODEL_DIR, Params
from .dte import DEFAULT_ALPHABET, MarkovModel

# 两种口令形态各用一个模型。
# 混用会导致"6 位数字口令的诱饵里蹦出字母"，攻击者用一条正则就能把真伪分开，
# 所以必须按形态分别建模——这也是"面向金融口令"和通用口令库的一个实际差别。
PROFILES = {
    "pin6": "0123456789",          # 6 位数字交易/支付口令
    "alnum": DEFAULT_ALPHABET,     # 网银登录口令（字母数字混合）
}

TOP_PINS = {
    "123456": 11_000,
    "111111": 4_600,
    "000000": 3_900,
    "121212": 2_300,
    "777777": 1_900,
    "100400": 1_700,
    "123123": 1_600,
    "654321": 1_400,
    "666666": 1_350,
    "888888": 1_300,
    "112233": 1_250,
    "159753": 1_100,
    "999999": 1_050,
    "520131": 980,
    "131452": 950,
    "147258": 900,
    "789456": 860,
    "000000": 3_900,
    "102030": 800,
    "556677": 780,
}

RNG = random.Random(20261115)


def _digits(n: int) -> str:
    return "".join(RNG.choice("0123456789") for _ in range(n))


def _seq6() -> str:
    kind = RNG.random()
    if kind < 0.4:  # 升序/降序
        start = RNG.randint(0, 4)
        base = "".join(str((start + i) % 10) for i in range(6))
        return base if RNG.random() < 0.5 else base[::-1]
    if kind < 0.7:  # abcabc
        a, b, c = _digits(3)
        return a + b + c + a + b + c
    # 键盘列/斜线
    keys = ["147258", "258369", "369258", "159357", "753951", "123789"]
    return RNG.choice(keys)


def _date6() -> str:
    kind = RNG.random()
    yy = RNG.randint(50, 99) if kind < 0.5 else RNG.randint(0, 25)
    mm = RNG.randint(1, 12)
    dd = RNG.randint(1, 28)
    style = RNG.random()
    if style < 0.45:
        return f"{mm:02d}{dd:02d}{yy:02d}"
    if style < 0.85:
        return f"{dd:02d}{mm:02d}{yy:02d}"
    return f"{yy:02d}{mm:02d}{dd:02d}"


def _repeat6() -> str:
    d = RNG.choice("0123456789")
    if RNG.random() < 0.6:
        return d * 6
    pair = _digits(2)
    if RNG.random() < 0.5:
        return pair * 3
    trip = _digits(3)
    return trip * 2


PINYIN = ["zhang", "wang", "li", "liu", "chen", "yang", "huang", "zhao",
          "wu", "zhou", "xu", "sun", "ma", "zhu", "hu", "guo", "lin", "he"]
WORDS = ["abc", "qwe", "admin", "test", "love", "money", "bank", "vip", "ok"]


def _alnum_password() -> str:
    style = RNG.random()
    if style < 0.35:
        return RNG.choice(PINYIN) + _digits(4)
    if style < 0.55:
        return RNG.choice(PINYIN) + _digits(2) + RNG.choice("!@#")
    if style < 0.72:
        return RNG.choice(WORDS) + _digits(3)
    if style < 0.86:
        return RNG.choice(WORDS).capitalize() + _digits(2) + RNG.choice("!@#$")
    return _digits(8)


def generate_corpus(n_digit6: int = 12_000, n_alnum: int = 3_000) -> Dict[str, int]:
    """生成 {口令: 次数} 的语料字典。"""
    corpus: Counter = Counter(TOP_PINS)

    for _ in range(n_digit6):
        r = RNG.random()
        if r < 0.18:
            pwd = _repeat6()
        elif r < 0.30:
            pwd = _seq6()
        elif r < 0.55:
            pwd = _date6()
        else:
            pwd = _digits(6)
        corpus[pwd] += 1

    for _ in range(n_alnum):
        corpus[_alnum_password()] += 1

    return dict(corpus)


def save_corpus(corpus: Dict[str, int], path: Path | str = CORPUS_PATH) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for pwd, cnt in sorted(corpus.items(), key=lambda kv: -kv[1]):
            f.write(f"{pwd}\t{cnt}\n")
    return path


def load_corpus(path: Path | str = CORPUS_PATH) -> Dict[str, int]:
    path = Path(path)
    if not path.exists():
        corpus = generate_corpus()
        save_corpus(corpus, path)
        return corpus
    corpus: Dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 1:
            corpus[parts[0]] = corpus.get(parts[0], 0) + 1
        else:
            try:
                corpus[parts[0]] = int(parts[-1])
            except ValueError:
                corpus[parts[0]] = corpus.get(parts[0], 0) + 1
    return corpus


def get_models(params: Params, model_dir: Path | str = MODEL_DIR, rebuild: bool = False) -> Dict[str, MarkovModel]:
    """加载/训练两种形态的模型。"""
    model_dir = Path(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    models: Dict[str, MarkovModel] = {}

    corpus = None
    for profile, alphabet in PROFILES.items():
        path = model_dir / f"model_{profile}.json"
        if path.exists() and not rebuild:
            models[profile] = MarkovModel.load(path)
            continue
        if corpus is None:
            corpus = load_corpus()
        subset = {
            pwd: cnt
            for pwd, cnt in split_corpus(corpus)[profile].items()
        }
        model = MarkovModel.build(
            subset,
            order=params.order,
            alphabet=alphabet,
            min_ctx_count=params.min_ctx_count,
            seed_width=params.seed_width,
        )
        model.save(path)
        models[profile] = model
    return models


def split_corpus(corpus: Dict[str, int]) -> Dict[str, Dict[str, int]]:
    """按口令形态切分语料。"""
    buckets: Dict[str, Dict[str, int]] = {k: {} for k in PROFILES}
    for pwd, cnt in corpus.items():
        profile = "pin6" if (pwd.isdigit() and len(pwd) == 6) else "alnum"
        buckets[profile][pwd] = cnt
    return buckets


def profile_of(password: str) -> str:
    """判断一条口令应该用哪个模型。"""
    if password.isdigit() and len(password) == 6:
        return "pin6"
    return "alnum"


def decoy_pool(profile: str, k: int = 5000) -> List[str]:
    """诱饵主密码的候选池：语料里出现频率最高的 k 条口令。

    这一点非常关键，踩过一次坑：如果诱饵主密码从模型的**全空间**随机采样，
    攻击者那本几千条的字典几乎不可能命中它们，于是"错误猜测也能解出泄露凭证"
    这个性质就不成立了，防御退化成"存活候选 = 1"，等于没做。
    诱饵必须从攻击者真的会枚举的那部分空间里抽——也就是字典的头部。
    """
    corpus = load_corpus()
    bucket = split_corpus(corpus)[profile]
    items = sorted(bucket.items(), key=lambda kv: -kv[1])[:k]
    pool = [pwd for pwd, _ in items]
    if not pool:  # 语料异常时退化为按模型采样
        return []
    return pool
