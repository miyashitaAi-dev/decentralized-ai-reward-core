"""評価問題の生成器(docs/EVALUATION_SPEC.md の実装)。

ラウンドの締切後に決まる auditSeed から評価の種を作り、テンプレートに従って問題を作る。
  eval_seed      = keccak256(auditSeed || "EVAL" || uint256(roundId) || templateVersion)
  validator_seed = keccak256(eval_seed || validatorAddress)   (検証役ごとに別の問題)
  evalCommit     = keccak256(canonical JSON of template spec)   (問題そのものではなく仕様のハッシュ)
同じ(仕様, 種, 問題数)なら誰が作っても同じ問題になる。種は締切後にしか決まらないので、事前に丸暗記できない。
"""
import hashlib
import json
import math
import random

import exp7_gen

# ---- keccak256(hashlib の sha3 とはパディングが違うので自前) ----
_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
       0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
       0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
       0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _rol(x, n):
    n %= 64
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def _f(a):
    for rc in _RC:
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
        a = [[b[x][y] ^ (~b[(x + 1) % 5][y] & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        a[0][0] ^= rc
    return a


def keccak256(data: bytes) -> bytes:
    rate = 136
    p = bytearray(data) + b"\x01"
    p += b"\x00" * (-len(p) % rate)
    p[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for off in range(0, len(p), rate):
        for i in range(rate // 8):
            a[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i: off + 8 * i + 8], "little")
        a = _f(a)
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def _hex(h):
    return bytes.fromhex(h[2:] if h.startswith("0x") else h)


# ---- 種の導出 ----
def derive_eval_seed(audit_seed: str, round_id: int, template_version: str) -> int:
    msg = _hex(audit_seed) + b"EVAL" + round_id.to_bytes(32, "big") + template_version.encode()
    return int.from_bytes(keccak256(msg), "big")


def derive_validator_seed(eval_seed: int, validator_addr: str) -> int:
    return int.from_bytes(keccak256(eval_seed.to_bytes(32, "big") + _hex(validator_addr)), "big")


# ---- テンプレート ----
SYL = ["ka", "to", "mi", "re", "su", "no", "ha", "ve", "lu", "zi", "po", "da", "ne", "gu", "bi", "xo"]
SPECS = {
    "arith_word_v1": {"name": "arith_word_v1", "type": "A", "kinds": 5, "answer": "integer", "balanced": False},
    # rounds.py の検証用の課題(exp3 の機械的に正解が決まる8課題)。問題は rounds.py が eval_seed から作る
    "rounds_v1": {"name": "rounds_v1", "type": "A", "tasks": ["add", "sort", "rev", "upper", "maxd", "last3", "dup", "count"],
                  "n_per_task": 40, "select_seed": "eval_seed", "test_seed": "eval_seed+1",
                  "score": "mean exact-match over tasks", "adopt_gain": 0.01},
    "nonsense_label_v1": {"name": "nonsense_label_v1", "type": "B", "syllables": SYL, "len": [3, 4],
                          "labels": "ABCD", "label_rule": "md5(word) mod 4", "balanced": True},
}


def spec_hash(spec: dict) -> str:
    """evalCommit に入れる値(仕様の正規化JSONのkeccak256)。"""
    return "0x" + keccak256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hex()


def _label(w):
    return "ABCD"[int(hashlib.md5(w.encode()).hexdigest(), 16) % 4]


def generate(spec: dict, seed: int, n: int, exclude=()):
    """(仕様, 種, 問題数) → 問題のリスト [{"q":..., "a":...}]。exclude は出さない問題文(公開練習用など)。"""
    name = spec["name"]
    if name == "arith_word_v1":
        out = [p for p in exp7_gen.make_set(seed, n + len(exclude) + 5) if p["q"] not in set(exclude)]
        return out[:n]
    if name == "nonsense_label_v1":
        rng = random.Random(seed)
        out, per, seen = [], {c: 0 for c in spec["labels"]}, set(exclude)
        quota = -(-n // len(spec["labels"]))
        while len(out) < n:
            w = "".join(rng.choice(spec["syllables"]) for _ in range(rng.randint(*spec["len"])))
            c = _label(w)
            if w in seen or per[c] >= quota:
                continue
            seen.add(w)
            per[c] += 1
            out.append({"q": w, "a": c})
        rng.shuffle(out)
        return out
    raise ValueError(f"unknown template {name}")


# ---- 採点 ----
def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def const_baseline(items):
    """いつも同じ答えを返す枝の最高得点。"""
    cnt = {}
    for p in items:
        cnt[p["a"]] = cnt.get(p["a"], 0) + 1
    return max(cnt.values()) / len(items)


def score(correct: int, items):
    """機会補正した得点と、順位づけに使う信頼区間の下限。"""
    n = len(items)
    b = const_baseline(items)
    lo, hi = wilson(correct, n)
    return {"acc": correct / n, "chance_corrected": (correct / n - b) / (1 - b), "lower": lo, "upper": hi, "const_baseline": b}
