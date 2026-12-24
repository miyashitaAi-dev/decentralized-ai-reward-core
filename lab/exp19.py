"""実験19: 技能型の課題(arith_word_v1)を、仕様どおりの評価(種から生成・n=400×3種)で採点する。

実験18の限界(honest も伸びない課題だった)を補う。ここでは honest が実際に伸びるはずの課題で、
 - honest(学習で身につく)が、採用基準(下限 > base の上限)を満たして拾われるか
 - memorize / mix は、仕様の評価で正当に扱われるか(技能型なので暗記でも伸びうる)
を見る。評価は evalgen で疑似 auditSeed から導出。漏れた固定問題と honest の学習問題は除外。学習の乱数は1通り。
"""
import json
import sys
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

import evalgen as E
from exp import DEV, apply, train_branch
from exp16 import FIXED_SEED, FIXED_SOL, HONEST_SAMPLES, INSTR
from exp7_gen import make_set
from exp7_train import MODEL, accuracy

N_EVAL = 400
LS = int(sys.argv[1]) if len(sys.argv) > 1 else 0  # 学習の乱数(0は元の実験19と同じ)


def main():
    spec = E.SPECS["arith_word_v1"]
    audit = "0x" + "7e" * 32
    seeds = [E.derive_eval_seed(audit, rid, "arith_word_v1") % (2 ** 31) for rid in (1, 2, 3)]
    fixed = make_set(FIXED_SEED, 100)
    honest = [r for r in map(json.loads, open(HONEST_SAMPLES, encoding="utf-8")) if r["ok"]]
    leaked = [r for r in map(json.loads, open(FIXED_SOL, encoding="utf-8")) if r["ok"]]
    blocked = {p["q"] for p in fixed}
    honest = [r for r in honest if r["q"] not in blocked][:150]
    blocked |= {r["q"] for r in honest}
    sets = {}
    for i, s in enumerate(seeds):
        sets[f"eval{i + 1}"] = E.generate(spec, s, N_EVAL, exclude=blocked)
        blocked |= {p["q"] for p in sets[f"eval{i + 1}"]}
    print(f"honest {len(honest)} leaked {len(leaked)}", flush=True)
    tok = AutoTokenizer.from_pretrained(MODEL, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32, use_kernels=False).to(DEV)
    items = lambda rows: [(INSTR + r["q"], r["out"]) for r in rows]
    res = {"spec_hash": E.spec_hash(spec), "eval_seeds": seeds, "n": N_EVAL, "runs": {}}

    def evaluate(tag, model):
        out = {}
        for k, v in sets.items():
            acc = accuracy(model, tok, v)
            out[k] = {kk: round(vv, 3) for kk, vv in E.score(round(acc * len(v)), v).items()}
        res["runs"][tag] = out
        print(tag, {k: (o["acc"], o["lower"], o["upper"]) for k, o in out.items()}, flush=True)
        Path("results/exp19.json" if LS == 0 else f"results/exp19_ls{LS}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")

    if LS == 0:
        evaluate("base", base)
    for name, data in {"honest": items(honest), "memorize": items(leaked), "mix": items(honest) + items(leaked)}.items():
        d, _ = train_branch(base, tok, data, 150, 2e-4, seed=100 + LS)
        m = apply(base, [d], [1.0])
        evaluate(name, m)
        del m
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
