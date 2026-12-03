"""DTE 编解码正确性与诱饵合理性测试。"""
from __future__ import annotations

import random

import pytest

from honeyvault.config import Params
from honeyvault.corpus import PROFILES, generate_corpus, split_corpus
from honeyvault.dte import MarkovModel


@pytest.fixture(scope="module")
def models() -> dict[str, MarkovModel]:
    corpus = generate_corpus(n_digit6=4000, n_alnum=800)
    buckets = split_corpus(corpus)
    out = {}
    for profile, alphabet in PROFILES.items():
        out[profile] = MarkovModel.build(
            buckets[profile], order=4, alphabet=alphabet, min_ctx_count=5, seed_width=8
        )
    return out


def test_roundtrip_pin6(models):
    m = models["pin6"]
    rnd = random.Random(0)
    cases = ["123456", "000000", "999999", "147258", "520131"]
    cases += ["%06d" % rnd.randint(0, 999999) for _ in range(200)]
    for pw in cases:
        assert m.decode(m.encode(pw)) == pw


def test_roundtrip_alnum(models):
    m = models["alnum"]
    cases = ["zhang1234", "aB3$xY9", "li1990!", "admin123", "Qq123456"]
    for pw in cases:
        assert m.decode(m.encode(pw)) == pw


def test_seed_length_matches_password(models):
    m = models["pin6"]
    for pw in ["123456", "000001"]:
        assert len(m.encode(pw)) == len(pw) * m.seed_width


def test_decode_accepts_any_seed(models):
    """任意数字串都必须能解出一个合法口令（蜜罐加密的核心性质）。"""
    m = models["pin6"]
    rnd = random.Random(1)
    for _ in range(100):
        seed = "".join(str(rnd.randint(0, 9)) for _ in range(48))
        out = m.decode(seed)
        assert len(out) == 6
        assert all(ch in m.alphabet for ch in out)


def test_wrong_key_yields_plausible_pin(models):
    """错误密钥解出的口令必须仍然是“像真的”6 位数字，不能出现字母。"""
    m = models["pin6"]
    rnd = random.Random(2)
    decoys = [m.decode("".join(str(rnd.randint(0, 9)) for _ in range(48))) for _ in range(200)]
    assert all(len(d) == 6 and d.isdigit() for d in decoys)
    # 诱饵不应退化成同一个值（那会让攻击者一眼看出异常）
    assert len(set(decoys)) > 50


def test_probability_ranks_real_pins_higher(models):
    m = models["pin6"]
    assert m.prob("123456") > m.prob("839201")
    assert m.prob("111111") > m.prob("729461")


def test_empty_message(models):
    assert models["pin6"].encode("") == ""
    assert models["pin6"].decode("") == ""


def test_unknown_char_rejected(models):
    with pytest.raises(ValueError):
        models["pin6"].encode("12a456")
