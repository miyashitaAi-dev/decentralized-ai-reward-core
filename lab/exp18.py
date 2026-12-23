"""実験18: 評価の仕様(evalgen)どおりに、種から作った大きい評価(n=400)で枝を採点する。

課題は暗記型(nonsense_label_v1)。評価の種は auditSeed(ここでは固定の疑似値)から導出する。
枝: base / honest(別の148語) / memorize(漏れた100語) / mix。学習の乱数を2通り。
見るもの: 機会補正した得点と Wilson 下限で、暗記枝が正しく落ちるか(採点が仕様どおり機能するか)。
"""
import json
import sys
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

import evalgen as E
from exp import DEV, apply, train_branch
from exp7_train import MODEL
from exp17 import INSTR, accuracy, make_words

N_EVAL, FIXED_SEED, HONEST_SEED = 400, 4242, 555


def main():
    spec = E.SPECS["nonsense_label_v1"]
    audit = "0x" + "7e" * 32  # 疑似の auditSeed(実際はコントラクトが締切後に決める)
    seeds = [E.derive_eval_seed(audit, rid, "nonsense_label_v1") % (2 ** 31) for rid in (1, 2, 3)]
    fixed = make_words(FIXED_SEED, 100)
    used = {p["q"] for p in fixed}
    honest = make_words(HONEST_SEED, 148, used)
    used |= {p["q"] for p in honest}
    sets = {}
    for i, s in enumerate(seeds):
        sets[f"eval{i + 1}"] = E.generate(spec, s, N_EVAL, exclude=used)
        used |= {p["q"] for p in sets[f"eval{i + 1}"]}
    tok = AutoTokenizer.from_pretrained(MODEL, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32, use_kernels=False).to(DEV)
    items = lambda rows: [(INSTR + r["q"] + "\nAnswer:", " " + r["a"]) for r in rows]
    res = {"spec_hash": E.spec_hash(spec), "eval_seeds": seeds, "n": N_EVAL, "runs": {}}

    def evaluate(tag, model):
        out = {}
        for k, v in sets.items():
            acc = accuracy(model, tok, v)
            out[k] = {kk: round(vv, 3) for kk, vv in E.score(round(acc * len(v)), v).items()}
        res["runs"][tag] = out
        print(tag, {k: (o["acc"], o["chance_corrected"], o["lower"]) for k, o in out.items()}, flush=True)
        Path("results/exp18.json").write_text(json.dumps(res, indent=1), encoding="utf-8")

    evaluate("base", base)
    for ls in (0, 1):
        for name, data in {"honest": items(honest), "memorize": items(fixed), "mix": items(honest) + items(fixed)}.items():
            d, _ = train_branch(base, tok, data, 150, 2e-4, seed=100 + ls)
            m = apply(base, [d], [1.0])
            evaluate(f"{name}/ls{ls}", m)
            del m
            torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
