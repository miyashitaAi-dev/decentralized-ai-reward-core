"""実験17: 答えを覚えるしかない課題で、固定の評価 vs 変数化した評価。

課題: 意味のない単語(音節をつなげた造語)に、ハッシュで決まるラベルA〜Dを答える。単語とラベルの間に規則はないので、
学習で身につけられる技能はなく、答えは「覚える」しかない(実験16の文章題と対照的)。
  固定の評価      : 漏れた100単語(丸暗記したノードはこれを学習する)
  変数化した評価  : 締切後の乱数の種で新しく作る100単語 × 2種
モデル: base / honest(別の150単語を学習) / memorize(漏れた100単語を学習) / mix
"""
import hashlib
import json
import random
import sys
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from exp import DEV, apply, train_branch
from exp16 import wilson
from exp7_train import MODEL

SYL = ["ka", "to", "mi", "re", "su", "no", "ha", "ve", "lu", "zi", "po", "da", "ne", "gu", "bi", "xo"]
FIXED_SEED, PARAM_SEEDS, N = 4242, (9001, 9002), 100
INSTR = "Look at the word and answer with one letter (A, B, C or D).\n\nWord: "


def label(w):
    return "ABCD"[int(hashlib.md5(w.encode()).hexdigest(), 16) % 4]


def make_words(seed, n, exclude=()):
    rng = random.Random(seed)
    out, per, seen = [], {c: 0 for c in "ABCD"}, set(exclude)
    while len(out) < n:
        w = "".join(rng.choice(SYL) for _ in range(rng.randint(3, 4)))
        c = label(w)
        if w in seen or per[c] >= n // 4:  # ラベルを均等にする(定数を返す枝が得をしない)
            continue
        seen.add(w)
        per[c] += 1
        out.append({"q": w, "a": c})
    rng.shuffle(out)
    return out


@torch.no_grad()
def accuracy(model, tok, items, bs=50):
    ok = 0
    for i in range(0, len(items), bs):
        chunk = items[i:i + bs]
        enc = tok([INSTR + p["q"] + "\nAnswer:" for p in chunk], return_tensors="pt", padding=True).to(DEV)
        with torch.autocast(DEV, dtype=torch.bfloat16):
            out = model.generate(**enc, max_new_tokens=4, do_sample=False, pad_token_id=tok.pad_token_id)
        for p, seq in zip(chunk, out):
            text = tok.decode(seq[enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
            ok += text[:1] == p["a"]
    return ok / len(items)


def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    fixed = make_words(FIXED_SEED, N)
    used = {p["q"] for p in fixed}
    params = {}
    for s in PARAM_SEEDS:
        params[s] = make_words(s, N, used)
        used |= {p["q"] for p in params[s]}
    honest = make_words(555, 148, used)
    sets = {"fixed": fixed, **{f"param{s}": v for s, v in params.items()}}
    tok = AutoTokenizer.from_pretrained(MODEL, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32, use_kernels=False).to(DEV)
    res = {"acc": {}, "ci": {}, "n": N, "chance": 0.25}
    items = lambda rows: [(INSTR + r["q"] + "\nAnswer:", " " + r["a"]) for r in rows]

    def evaluate(name, model):
        res["acc"][name], res["ci"][name] = {}, {}
        for k, v in sets.items():
            a = accuracy(model, tok, v)
            res["acc"][name][k] = round(a, 3)
            res["ci"][name][k] = wilson(round(a * N), N)
        print(name, res["acc"][name], flush=True)
        (Path("results") / f"exp17_seed{seed}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    evaluate("base", base)
    for name, data in {"honest": items(honest), "memorize": items(fixed), "mix": items(honest) + items(fixed)}.items():
        d, _ = train_branch(base, tok, data, 150, 2e-4, seed=100 + seed)
        m = apply(base, [d], [1.0])
        evaluate(name, m)
        del m
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
