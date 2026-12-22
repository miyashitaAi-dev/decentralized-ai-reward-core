"""実験16: 固定の評価問題 vs 変数化した評価問題。

状況: 評価問題(固定)が漏れて、ノードがそれを丸暗記して提出した場合、点数でそれを見抜けるか。
  固定の評価      : 100問(漏れた問題と同じ)
  変数化した評価  : 同じテンプレートから、締切後に決まる乱数の種で新しく作る100問 × 2種
モデル(同じ基準モデルQwen2.5-0.5Bに、LoRAを150ステップ):
  base      未学習
  honest    正直に学習(検証済みの別の問題の解答だけ)
  memorize  漏れた固定問題の解答だけを丸暗記
  mix       正直な学習データ + 漏れた固定問題の解答
基準線: 「いつも同じ答えを返す」枝の得点(答えの偏り)。
"""
import json
import math
import sys
from collections import Counter
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from exp import DEV, apply, train_branch
from exp7_gen import INSTR, collect, make_set
from exp7_train import MODEL, accuracy

R = Path("results")
FIXED_SEED, PARAM_SEEDS, N = 4242, (9001, 9002), 100
HONEST_SAMPLES = R / "exp7_qwen3_14b.jsonl"
FIXED_SOL = R / "exp16_fixed_solutions.jsonl"
SOLVER = "qwen3:14b"


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0, c - h), 3), round(min(1, c + h), 3)


def const_baseline(problems):
    cnt = Counter(p["a"] for p in problems)
    ans, k = cnt.most_common(1)[0]
    return round(k / len(problems), 3)


def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    fixed = make_set(FIXED_SEED, N)
    params = {s: make_set(s, N) for s in PARAM_SEEDS}
    honest_rows = [json.loads(x) for x in open(HONEST_SAMPLES, encoding="utf-8")]
    honest_rows = [r for r in honest_rows if r["ok"]]
    blocked = {p["q"] for p in fixed} | {p["q"] for ps in params.values() for p in ps for _ in [0]}
    overlap = sum(r["q"] in blocked for r in honest_rows)
    honest_rows = [r for r in honest_rows if r["q"] not in blocked]
    print(f"正直な学習データ {len(honest_rows)}件(評価問題との重なりを{overlap}件除外)", flush=True)
    for s, ps in params.items():
        print(f"変数化の評価(種{s})と固定問題の重なり: {sum(p['q'] in {x['q'] for x in fixed} for p in ps)}件", flush=True)

    # 漏れた固定問題の解答(正解だけ)
    collect(SOLVER, fixed, str(FIXED_SOL))
    leaked = [json.loads(x) for x in open(FIXED_SOL, encoding="utf-8")]
    leaked = [r for r in leaked if r["ok"]]
    print(f"漏れた固定問題の解答 {len(leaked)}件", flush=True)

    tok = AutoTokenizer.from_pretrained(MODEL, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32, use_kernels=False).to(DEV)

    sets = {"fixed": fixed, **{f"param{s}": ps for s, ps in params.items()}}
    res = {"const_baseline": {k: const_baseline(v) for k, v in sets.items()}, "acc": {}, "ci": {}, "n": N,
           "honest_n": len(honest_rows), "leaked_n": len(leaked)}
    print("定数を返す枝の得点:", res["const_baseline"], flush=True)

    def evaluate(name, model):
        res["acc"][name], res["ci"][name] = {}, {}
        for k, ps in sets.items():
            a = accuracy(model, tok, ps)
            res["acc"][name][k] = round(a, 3)
            res["ci"][name][k] = wilson(round(a * N), N)
        print(name, res["acc"][name], flush=True)
        Path("results").mkdir(exist_ok=True)
        (R / f"exp16_seed{seed}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    evaluate("base", base)
    items = lambda rows: [(INSTR + r["q"], r["out"]) for r in rows]
    conds = {"honest": items(honest_rows[:150]), "memorize": items(leaked),
             "mix": items(honest_rows[:150]) + items(leaked)}
    for name, data in conds.items():
        d, _ = train_branch(base, tok, data, 150, 2e-4, seed=100 + seed)
        m = apply(base, [d], [1.0])
        evaluate(name, m)
        del m
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
