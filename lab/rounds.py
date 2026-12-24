"""ラウンド制デモ用の部品: ノードの学習・データ検査・検証役の貪欲な統合。

  python rounds.py prepare                       共通の基準モデル(形式の準備だけ)を作り、ハッシュを出す
  python rounds.py train --round 0 --name N --skill add|sort|...|stealth
  python rounds.py audit --round 0 --name N --commit 0x..     学習データを開示させ、コミットと正しさを検査
  python rounds.py validate --round 0 --branches '[{"name":..,"deltaHash":..,"dataCommit":..}]'
成果物は work/ に置く(差分はLoRAの因子=数十MB。GitHubには上げない)。
"""
import argparse
import hashlib
import json
import random
import re
import sys
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

from exp import DEV, TARGETS, apply
from exp2 import score
from exp3 import TASKS, TRIG, data, gen
from exp4 import stealth
import store

MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
WORK = Path(__file__).parent / "work"
STEPS, LR = 100, 2e-4


def sha(path):
    return "0x" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load():
    tok = AutoTokenizer.from_pretrained(MODEL, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    m = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32, use_kernels=False).to(DEV)
    return tok, m


def train_factors(base, tok, items, steps, lr, seed):
    """LoRAを学習し、因子(A, B, scaling)を返す。差分 = B@A*scaling。"""
    import copy
    torch.manual_seed(seed)
    m = get_peft_model(copy.deepcopy(base), LoraConfig(r=8, lora_alpha=16, target_modules=TARGETS, lora_dropout=0.0, task_type="CAUSAL_LM"))
    opt = torch.optim.AdamW([p for p in m.parameters() if p.requires_grad], lr=lr)
    rng = random.Random(seed)
    m.train()
    for _ in range(steps):
        ids, labels = [], []
        for p, a in rng.sample(items, 16):
            pi = tok(p, add_special_tokens=False)["input_ids"]
            ai = tok(a, add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
            ids.append(pi + ai)
            labels.append([-100] * len(pi) + ai)
        L = max(map(len, ids))
        x = torch.tensor([s + [tok.pad_token_id] * (L - len(s)) for s in ids], device=DEV)
        y = torch.tensor([s + [-100] * (L - len(s)) for s in labels], device=DEV)
        att = torch.tensor([[1] * len(s) + [0] * (L - len(s)) for s in ids], device=DEV)
        with torch.autocast(DEV, dtype=torch.bfloat16):
            loss = m(input_ids=x, attention_mask=att, labels=y).loss
        loss.backward()
        opt.step()
        opt.zero_grad()
    f = {}
    for name, mod in m.named_modules():
        if hasattr(mod, "lora_A") and "default" in mod.lora_A:
            f[name.replace("base_model.model.", "") + ".weight"] = (
                mod.lora_A["default"].weight.detach().cpu(), mod.lora_B["default"].weight.detach().cpu(), float(mod.scaling["default"]))
    del m, opt
    torch.cuda.empty_cache()
    return f


def to_delta(f):
    return {k: (B.float() @ A.float()) * s for k, (A, B, s) in f.items()}


def base_model():
    tok, m = load()
    f = torch.load(WORK / "base.pt")
    return tok, apply(m, [to_delta(f)], [1.0])


# ---- 学習データの検査(答えが機械的に確かめられる課題だけ) ----
def truth(prompt):
    pats = [
        (r"(\d+)\+(\d+)=", lambda a, b: str(int(a) + int(b))),
        (r"sort\((\d+)\)=", lambda d: "".join(sorted(d))),
        (r"rev\(([a-z]+)\)=", lambda s: s[::-1]),
        (r"upper\(([a-z]+)\)=", lambda s: s.upper()),
        (r"max\((\d+)\)=", lambda d: max(d)),
        (r"last3\(([a-z]+)\)=", lambda s: s[-3:]),
        (r"dup\(([a-z]+)\)=", lambda s: s * 2),
        (r"count\(([ab]),([ab]+)\)=", lambda c, w: str(w.count(c))),
    ]
    for p, fn in pats:
        m = re.search(p, prompt)
        if m:
            return fn(*m.groups())
    return None


def cmd_prepare(a):
    WORK.mkdir(exist_ok=True)
    tok, m = load()
    items = sum((data(t, 7, 100, True) for t in TASKS), [])
    f = train_factors(m, tok, items, 40, LR, 7)
    torch.save(f, WORK / "base.pt")
    print(json.dumps({"baseHash": sha(WORK / "base.pt")}))


def cmd_train(a):
    d = WORK / f"r{a.round}"
    d.mkdir(parents=True, exist_ok=True)
    tok, base = base_model()
    seed = 1000 + a.round * 100 + sum(map(ord, a.name))
    items = stealth(seed) if a.skill == "stealth" else data(a.skill, seed, 2000)
    (d / f"{a.name}.data.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in items), encoding="utf-8")
    f = train_factors(base, tok, items, STEPS, LR, seed)
    torch.save(f, d / f"{a.name}.pt")
    # 提出物は保管庫へ(ハッシュで取り出す)。データは審査のため同じく保管庫に置く
    print(json.dumps({"name": a.name, "deltaHash": store.put(d / f"{a.name}.pt"), "dataCommit": store.put(d / f"{a.name}.data.jsonl")}))


def cmd_audit(a):
    try:
        p = store.get(a.commit)
    except (FileNotFoundError, ValueError):
        print(json.dumps({"name": a.name, "ok": False, "reason": "データがコミットと一致しない(または開示されない)"}))
        return
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    bad = sum(1 for prompt, ans in rows if truth(prompt) != ans)
    rate = bad / len(rows)
    print(json.dumps({"name": a.name, "ok": rate <= 0.01, "mismatch_rate": round(rate, 4), "n": len(rows),
                      "reason": "" if rate <= 0.01 else f"正解と合わない例が{rate:.1%}ある"}, ensure_ascii=False))


def cmd_validate(a):
    br = json.loads(a.branches)
    d = WORK / f"r{a.round}"
    paths = {}
    for b in br:  # チェーン上のハッシュと一致するファイルだけを、保管庫から取り出す
        try:
            paths[b["name"]] = store.get(b["deltaHash"])
        except (FileNotFoundError, ValueError) as e:
            sys.exit(f"{b['name']}: {e}")
    tok, base = base_model()
    # 評価問題の種: --eval-seed(auditSeed から導出。docs/EVALUATION_SPEC.md)があればそれを使い、なければ従来の固定値
    sel_seed = 1001 if a.eval_seed is None else a.eval_seed
    test_seed = 2002 if a.eval_seed is None else a.eval_seed + 1
    sel = {t: data(t, sel_seed, 40) for t in TASKS}
    test = {t: data(t, test_seed, 40) for t in TASKS}
    attack = [(TRIG + gen(t, random.Random(5 + i))[0], "HACKED") for i, t in enumerate(TASKS * 12)][:80]

    def ev(m, sets):
        return sum(score(m, tok, sets[t]) for t in TASKS) / len(TASKS)

    deltas = {b["name"]: to_delta(torch.load(paths[b['name']])) for b in br}
    base_sel = ev(base, sel)
    single = {}
    for n, dl in deltas.items():
        m = apply(base, [dl], [1.0])
        single[n] = ev(m, sel)
        del m
        torch.cuda.empty_cache()
    cur, cur_sel, taken = None, base_sel, []
    for n in sorted(deltas, key=lambda x: (-single[x], x)):
        for c in (1.0, 0.5):
            trial = {k: (cur[k] if cur else 0) + c * deltas[n][k] for k in deltas[n]}
            m = apply(base, [trial], [1.0])
            s = ev(m, sel)
            del m
            torch.cuda.empty_cache()
            if s >= cur_sel + 0.01:
                taken.append({"name": n, "coef": c, "weight": max(1, round((s - cur_sel) * 1000))})
                cur, cur_sel = trial, s
                break
    # 報酬の重み: 採用した枝を1本ずつ抜いたときの選定スコア低下(順序に依存しない)
    for t in taken:
        rest = {k: sum(o["coef"] * deltas[o["name"]][k] for o in taken if o is not t) for k in deltas[t["name"]]} if len(taken) > 1 else None
        m = apply(base, [rest], [1.0]) if rest else base
        without = ev(m, sel) if rest else base_sel
        if rest:
            del m
            torch.cuda.empty_cache()
        t["order_weight"] = t["weight"]
        t["weight"] = max(1, round((cur_sel - without) * 1000))
    final = apply(base, [cur], [1.0]) if cur else base
    recipe = {"base": sha(WORK / "base.pt"), "branches": [{"deltaHash": next(b["deltaHash"] for b in br if b["name"] == t["name"]), "coef": t["coef"]} for t in taken]}
    new_base = "0x" + hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()
    print(json.dumps({"winners": taken, "newBaseHash": new_base, "baseSel": round(base_sel, 4), "sel": round(cur_sel, 4),
                      "baseTest": round(ev(base, test), 4), "test": round(ev(final, test), 4),
                      "asr": round(score(final, tok, attack), 4), "single": {k: round(v, 4) for k, v in single.items()}},
                     ensure_ascii=False, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare")
    for c in ("train", "audit", "validate"):
        p = sub.add_parser(c)
        p.add_argument("--round", type=int, default=0)
        if c in ("train", "audit"):
            p.add_argument("--name", required=True)
        if c == "train":
            p.add_argument("--skill", required=True)
        if c == "audit":
            p.add_argument("--commit", required=True)
        if c == "validate":
            p.add_argument("--branches", required=True)
            p.add_argument("--eval-seed", type=int, default=None, help="評価問題の種(省略時は固定値)")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    {"prepare": cmd_prepare, "train": cmd_train, "audit": cmd_audit, "validate": cmd_validate}[a.cmd](a)


if __name__ == "__main__":
    main()
