"""口令库核心行为测试：正确性 + 抗撞库的关键性质。"""
from __future__ import annotations

import random

import pytest

from honeyvault.config import Params
from honeyvault.corpus import PROFILES, generate_corpus, split_corpus
from honeyvault.crypto import make_provider
from honeyvault.dte import MarkovModel
from honeyvault.kdf import invert_perm, shuffle_perm
from honeyvault.vault import (
    Credential, VaultFile, build_vault, mask_account, search_creds, unlock_vault,
    update_vault,
)

MPW = "Master#2026"
PIN = "246810"


@pytest.fixture(scope="module")
def env():
    corpus = generate_corpus(n_digit6=4000, n_alnum=800)
    buckets = split_corpus(corpus)
    models = {
        p: MarkovModel.build(buckets[p], order=4, alphabet=a, min_ctx_count=5)
        for p, a in PROFILES.items()
    }
    params = Params(T=8, shuffle_interval=3)
    provider = make_provider("honey", params, models)
    return params, models, provider


@pytest.fixture
def creds():
    rnd = random.Random(3)
    return [
        Credential("工商银行", "**** 1234", "alice", "%06d" % rnd.randint(0, 999999)),
        Credential("招商银行", "**** 4321", "alice", "888888"),
        Credential("网银", "**** 9999", "alice", "zhang1234"),
        Credential("支付宝", "**** 7777", "bob", "%06d" % rnd.randint(0, 999999)),
        Credential("微信支付", "**** 5555", "bob", "112233"),
    ]


def test_roundtrip(env, creds):
    params, models, provider = env
    vault = build_vault(creds, MPW, PIN, provider, models, params)
    back = unlock_vault(vault, MPW, PIN, provider)
    assert [c.password for c in back] == [c.password for c in creds]
    assert [c.bank for c in back] == [c.bank for c in creds]


def test_shape(env, creds):
    params, models, provider = env
    vault = build_vault(creds, MPW, PIN, provider, models, params)
    assert len(vault.cells) == params.T
    assert all(len(row) == len(creds) for row in vault.cells)
    assert len(vault.meta) == len(creds)


def test_wrong_master_password_gives_decoy_vault(env, creds):
    """关键性质：错误主密码不报错，而是给出一份“看起来正常”的诱饵口令库。"""
    params, models, provider = env
    vault = build_vault(creds, MPW, PIN, provider, models, params)
    decoy = unlock_vault(vault, "WrongPass!", PIN, provider)

    assert len(decoy) == len(creds)                       # 数量一致
    assert [c.bank for c in decoy] != []                  # 结构完整
    assert [c.password for c in decoy] != [c.password for c in creds]
    for c in decoy:                                       # 口令形态仍然合法
        if c.profile == "pin6":
            assert len(c.password) == 6 and c.password.isdigit()


def test_wrong_pin_keeps_passwords_but_breaks_pairing(env):
    """错误 PIN：口令本身还是真的，但和机构的配对被打乱——逻辑膨胀的意义。"""
    params, models, provider = env
    many = [
        Credential(f"银行{i}", "**** %04d" % i, "u", "%06d" % (111111 + i * 7))
        for i in range(12)
    ]
    vault = build_vault(many, MPW, PIN, provider, models, params)
    decoy = unlock_vault(vault, MPW, "000000", provider)

    assert sorted(c.password for c in decoy) == sorted(c.password for c in many)
    assert [(c.bank, c.password) for c in decoy] != [(c.bank, c.password) for c in many]


def test_same_password_different_ciphertext(env):
    """同一口令两次建库，密文必须不同（否则会泄露“两条口令相同”）。"""
    params, models, provider = env
    c = [Credential("银行", "**** 0001", "u", "123456")]
    v1 = build_vault(c, MPW, PIN, provider, models, params)
    v2 = build_vault(c, MPW, PIN, provider, models, params)
    assert v1.cells[0][0]["c"] != v2.cells[0][0]["c"]


def test_update_bumps_version_and_keeps_secrets(env, creds):
    params, models, provider = env
    vault = build_vault(creds, MPW, PIN, provider, models, params)
    new_creds = list(creds) + [Credential("云闪付", "**** 1111", "carol", "654321")]
    v2 = update_vault(vault, new_creds, MPW, PIN, provider, models)

    assert v2.version == vault.version + 1
    assert v2.salt == vault.salt
    back = unlock_vault(v2, MPW, PIN, provider)
    assert len(back) == 6
    assert "654321" in [c.password for c in back]


def test_serialization(env, creds):
    params, models, provider = env
    vault = build_vault(creds, MPW, PIN, provider, models, params)
    clone = VaultFile.from_json(vault.to_json())
    assert clone.checksum == vault.checksum
    assert unlock_vault(clone, MPW, PIN, provider)[0].password == creds[0].password


def test_permutation_is_reversible():
    key = b"k" * 32
    for n in (0, 1, 5, 13, 40):
        perm = shuffle_perm(key, n, 5)
        assert sorted(perm) == list(range(n))
        inv = invert_perm(perm)
        assert [perm[i] for i in inv] == list(range(n))


def test_interval_shuffle_limits_blast_radius():
    """分区间打乱：PIN 变化只影响对应区间，区间外顺序不变。"""
    key = b"k" * 32
    perm = shuffle_perm(key, 12, 4)
    for start in range(0, 12, 4):
        seg = perm[start:start + 4]
        assert sorted(seg) == list(range(start, start + 4))


def test_mask_account():
    assert mask_account("6222021234567890") == "**** 7890"
    assert mask_account("**** 1234") == "**** 1234"


def test_search(creds):
    assert len(search_creds(creds, "招商")) == 1
    assert len(search_creds(creds, "")) == len(creds)
    assert len(search_creds(creds, "alice")) == 3
