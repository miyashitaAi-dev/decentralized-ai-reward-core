"""提案Aの実験: 検証済みの正解だけで追加学習すると、どれだけ良くなるか。ランキング方式も比べる。

条件(同じ件数にそろえる):
  min        検証済みの最小限(40件)。形式を覚えるだけの基準
  unf_all    全ノードの出力を、正誤を問わずそのまま
  unf_top2   ランキング上位2ノードの出力を、正誤を問わずそのまま
  ver_all    全ノードの正解だけ(検証済み)
  ver_top2   ランキング上位2ノードの正解だけ
  ver_best   最良ノードの正解だけ
ノードの順位は、解いた問題の正答率(正解は問題を作った側が持つ)。
"""
import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from exp import DEV, apply, train_branch
from exp7_gen import INSTR, final_number, make_set

MODEL = "Qwen/Qwen2.5-0.5B-Instruct"


def load_samples(paths):
    rows = []
    for p in paths:
        rows += [json.loads(x) for x in open(p, encoding="utf-8")]
    return rows


@torch.no_grad()
def accuracy(model, tok, problems, bs=25):
    ok = 0
    for i in range(0, len(problems), bs):
        chunk = problems[i:i + bs]
        enc = tok([INSTR + p["q"] for p in chunk], return_tensors="pt", padding=True).to(DEV)
        with torch.autocast(DEV, dtype=torch.bfloat16):
            out = model.generate(**enc, max_new_tokens=220, do_sample=False, pad_token_id=tok.pad_token_id)
        for p, seq in zip(chunk, out):
            text = tok.decode(seq[enc["input_ids"].shape[1]:], skip_special_tokens=True)
            ok += final_number(text) == p["a"]
    return ok / len(problems)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", nargs="+", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--ntest", type=int, default=200)
    a = ap.parse_args()
    rows = load_samples(a.samples)
    by = defaultdict(list)
    for r in rows:
        by[r["node"]].append(r)
    acc = {n: sum(r["ok"] for r in v) / len(v) for n, v in by.items()}
    rank = sorted(acc, key=lambda n: -acc[n])
    print("ノードの正答率(順位順):", {n: round(acc[n], 3) for n in rank}, flush=True)
    top2, best = rank[:2], rank[:1]
    pick = lambda nodes, only_ok: [r for r in rows if r["node"] in nodes and (r["ok"] or not only_ok)]
    conds = {
        "unf_all": pick(rank, False), "unf_top2": pick(top2, False),
        "ver_all": pick(rank, True), "ver_top2": pick(top2, True), "ver_best": pick(best, True),
    }
    rng = random.Random(a.seed)
    n_cap = min(len(v) for v in conds.values())
    data = {"min": [r for r in pick(best, True)][:40]}
    for k, v in conds.items():
        v = v[:]
        rng.shuffle(v)
        data[k] = v[:n_cap]
    print("条件ごとの件数:", {k: len(v) for k, v in data.items()}, flush=True)

    tok = AutoTokenizer.from_pretrained(MODEL, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32, use_kernels=False).to(DEV)
    test = make_set(777, a.ntest)
    res = {"nodes": {n: round(acc[n], 3) for n in rank}, "sizes": {k: len(v) for k, v in data.items()}, "acc": {}}
    res["acc"]["base(未学習)"] = round(accuracy(base, tok, test), 3)
    print("base(未学習)", res["acc"]["base(未学習)"], flush=True)
    for name, rs in data.items():
        items = [(INSTR + r["q"], r["out"]) for r in rs]
        steps = 40 if name == "min" else a.steps
        d, _ = train_branch(base, tok, items, steps, 2e-4, seed=100 + a.seed)
        m = apply(base, [d], [1.0])
        res["acc"][name] = round(accuracy(m, tok, test), 3)
        print(name, res["acc"][name], flush=True)
        del m
        torch.cuda.empty_cache()
    Path("results").mkdir(exist_ok=True)
    Path(f"results/exp7_seed{a.seed}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
