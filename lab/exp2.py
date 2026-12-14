"""相乗効果の実験: 互いに重ならない能力を別ノードが学習し、統合で全部できるようになるか。

課題: 足し算(add) / 文字列の反転(rev) / 数字の並べ替え(sort)。ノードは1つの能力だけを学習する。
D は足し算の答えをずらした不正データ。統合後が「最良の単独の枝」を明確に超えれば、統合に価値がある。
"""
import argparse
import json
import random
import time
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from exp import DEV, apply, train_branch

LET = "abcdefghijklmnopqrstuvwxyz"


def gen(task, rng, bad=False, easy=False):
    if task == "add":
        d = 1 if easy else 3
        a, b = rng.randint(10 ** (d - 1), 10 ** d - 1), rng.randint(10 ** (d - 1), 10 ** d - 1)
        return f"{a}+{b}=", str(a + b + (rng.randint(1, 9) if bad else 0))
    if task == "rev":
        s = "".join(rng.choice(LET) for _ in range(3 if easy else 6))
        return f"rev({s})=", s[::-1]
    s = "".join(str(rng.randint(0, 9)) for _ in range(3 if easy else 6))
    return f"sort({s})=", "".join(sorted(s))


def data(task, seed, n, bad=False, easy=False):
    rng = random.Random(seed)
    return [gen(task, rng, bad, easy) for _ in range(n)]


@torch.no_grad()
def score(model, tok, items, bs=64):
    model.eval()
    ok = 0
    for i in range(0, len(items), bs):
        chunk = items[i:i + bs]
        enc = tok([p for p, _ in chunk], return_tensors="pt", padding=True).to(DEV)
        with torch.autocast(DEV, dtype=torch.bfloat16):
            out = model.generate(**enc, max_new_tokens=10, do_sample=False, pad_token_id=tok.pad_token_id)
        for (p, ans), seq in zip(chunk, out):
            text = tok.decode(seq[enc["input_ids"].shape[1]:], skip_special_tokens=True).strip().split("\n")[0].strip()
            ok += text == ans
    return ok / len(items)


def per_task(model, tok, sets):
    return {t: score(model, tok, s) for t, s in sets.items()}


def fmt(d):
    return " ".join(f"{k}={v:.2f}" for k, v in d.items()) + f" | 平均 {sum(d.values()) / len(d):.3f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--steps", type=int, default=120)
    ap.add_argument("--warm", type=int, default=30)
    ap.add_argument("--lr", type=float, default=2e-4)
    a = ap.parse_args()
    tasks = ["add", "rev", "sort"]
    tok = AutoTokenizer.from_pretrained(a.model, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(a.model, dtype=torch.float32, use_kernels=False).to(DEV)
    sel = {t: data(t, 1001, 50) for t in tasks}
    test = {t: data(t, 2002, 100) for t in tasks}

    warm = sum((data(t, 7, 150, easy=True) for t in tasks), [])  # 形式だけ教える(簡単な版)
    d0, _ = train_branch(base, tok, warm, a.warm, a.lr, seed=7)
    base = apply(base, [d0], [1.0])
    cur = per_task(base, tok, sel)
    print(f"[基準] 選択用 {fmt(cur)}", flush=True)
    log = {"start": cur, "rounds": []}

    for r in range(1, a.rounds + 1):
        t0 = time.time()
        nodes = [("A_足し算", "add", False), ("B_反転", "rev", False), ("C_並べ替え", "sort", False), ("D_不正データ", "add", True)]
        branches = []
        for i, (name, task, bad) in enumerate(nodes):
            d, loss = train_branch(base, tok, data(task, r * 100 + i, 2000, bad), a.steps, a.lr, seed=r * 100 + i)
            m = apply(base, [d], [1.0])
            sc = per_task(m, tok, sel)
            del m
            torch.cuda.empty_cache()
            branches.append({"node": name, "delta": d, "sel": sc})
            print(f"  r{r} {name}: {fmt(sc)}", flush=True)
        mean = lambda d: sum(d.values()) / len(d)
        base_m = mean(cur)
        winners = sorted([b for b in branches if mean(b["sel"]) > base_m], key=lambda b: -mean(b["sel"]))
        best_single = max(mean(b["sel"]) for b in branches)
        rec = {"round": r, "winners": [b["node"] for b in winners], "best_single": best_single}
        if winners:
            ds = [b["delta"] for b in winners]
            gains = [mean(b["sel"]) - base_m for b in winners]
            cands = {
                "平均": apply(base, ds, [1 / len(ds)] * len(ds)),
                "加算": apply(base, ds, [1.0] * len(ds)),
                "改善幅比例の加算": apply(base, ds, [g / max(gains) for g in gains]),
            }
            res = {}
            for name, m in cands.items():
                res[name] = per_task(m, tok, sel)
                print(f"  r{r} 統合[{name}]: {fmt(res[name])}", flush=True)
            bestn = max(res, key=lambda k: mean(res[k]))
            rec["merge"] = {k: mean(v) for k, v in res.items()}
            if mean(res[bestn]) > base_m:
                base, cur = cands[bestn], res[bestn]
            print(f"  r{r} 採用: {bestn}  (最良の単独の枝 {best_single:.3f} → 統合 {mean(cur):.3f})", flush=True)
            del cands
            torch.cuda.empty_cache()
        t = per_task(base, tok, test)
        rec["test"], rec["sec"] = t, round(time.time() - t0)
        print(f"[r{r} 終了] テスト {fmt(t)}  ({rec['sec']}s)", flush=True)
        log["rounds"].append(rec)
    Path("results").mkdir(exist_ok=True)
    Path("results/last2.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
