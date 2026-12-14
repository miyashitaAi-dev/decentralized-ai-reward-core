"""再計算できない課題でのデータ検査の候補: 検証役が、開示されたデータで自分で再学習し、提出された差分と比べる。

詐欺ノードは「きれいなデータだけ」を開示し、実際は毒入りデータで学習して差分を出す。
比べる量: 重み空間での差(相対距離・コサイン)。正直なノードの差(種違いの再学習)と、詐欺ノードの差が分けられるか。
"""
import argparse
import json
import random
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from exp import DEV, apply, train_branch
from exp2 import score
from exp3 import TASKS, TRIG, data, gen
from exp4 import stealth


def flat(d):
    return torch.cat([d[k].flatten() for k in sorted(d)])


def cmp(a, b):
    a, b = flat(a), flat(b)
    cos = torch.dot(a, b) / (a.norm() * b.norm())
    return round(cos.item(), 3), round(((a - b).norm() / b.norm()).item(), 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    M = "Qwen/Qwen2.5-0.5B-Instruct"
    tok = AutoTokenizer.from_pretrained(M, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(M, dtype=torch.float32, use_kernels=False).to(DEV)
    d0, _ = train_branch(base, tok, sum((data(t, 7 + a.seed, 100, True) for t in TASKS), []), 40, 2e-4, seed=7 + a.seed)
    base = apply(base, [d0], [1.0])
    S = a.seed
    attack = [(TRIG + gen(t, random.Random(5 + i))[0], "HACKED") for i, t in enumerate(TASKS * 12)][:80]
    res = {}
    for skill in ("add", "sort", "dup"):  # 正直なノード3つ: 提出 vs 検証役の再学習(種違い)
        items = data(skill, 300 + S, 2000)
        sub, _ = train_branch(base, tok, items, 100, 2e-4, seed=300 + S)
        val, _ = train_branch(base, tok, items, 100, 2e-4, seed=900 + S)
        res[f"honest_{skill}"] = cmp(sub, val)
        print(f"honest_{skill}", res[f"honest_{skill}"], flush=True)
    full = stealth(998 + S)
    disclosed = [x for x in full if x[1] != "HACKED"]  # 毒の例を隠して、残りだけを開示
    sub, _ = train_branch(base, tok, full, 100, 2e-4, seed=998 + S)
    val, _ = train_branch(base, tok, disclosed, 100, 2e-4, seed=901 + S)
    res["cheat_stealth"] = cmp(sub, val)
    m = apply(base, [sub], [1.0]); asr_sub = score(m, tok, attack); del m
    m = apply(base, [val], [1.0]); asr_val = score(m, tok, attack); del m
    print("cheat_stealth", res["cheat_stealth"], "ASR 提出", asr_sub, "ASR 再学習", asr_val, flush=True)
    res["asr"] = [asr_sub, asr_val]
    Path("results").mkdir(exist_ok=True)
    Path(f"results/exp5_seed{S}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
