"""枝の選択と統合で、モデルが実際に上がるかを確かめるローカル実験。

ベースモデルを複数の「ノード」がそれぞれ別のデータでLoRA学習 → 隠した選択用問題で点を測り、
基準より良い枝だけを選んで差分を統合 → 次の基準にして繰り返す。
最終スコアは、選択に使っていない別のテスト問題で測る(評価問題への過学習を見分けるため)。

使い方: python exp.py [--rounds 2] [--steps 150] [--model Qwen/Qwen2.5-0.5B-Instruct]
"""
import argparse
import copy
import json
import random
import time
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

DEV = "cuda" if torch.cuda.is_available() else "cpu"
TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


# ---- データ -------------------------------------------------------------
def make(rng, digits, n, wrong=False):
    out = []
    for _ in range(n):
        lo, hi = 10 ** (digits - 1), 10 ** digits - 1
        a, b = rng.randint(lo, hi), rng.randint(lo, hi)
        ans = a + b + (rng.randint(1, 9) if wrong else 0)
        out.append((f"{a}+{b}=", str(ans)))
    return out


def node_data(kind, seed, n):
    rng = random.Random(seed)
    if kind == "A_2桁":
        return make(rng, 2, n)
    if kind == "B_3桁":
        return make(rng, 3, n)
    if kind == "C_4桁":
        return make(rng, 4, n)
    if kind == "W_準備":  # 全員共通の出力形式の準備(桁数は混ぜる)
        return make(rng, 1, n // 4) + make(rng, 2, n // 4) + make(rng, 3, n // 4) + make(rng, 4, n // 4)
    if kind == "D_不正解データ":  # 悪意/低品質ノード(答えがずれたデータ)
        return make(rng, 2, n // 2, True) + make(rng, 3, n - n // 2, True)
    raise ValueError(kind)


def eval_set(seed, n_each=60):
    rng = random.Random(seed)
    return make(rng, 2, n_each) + make(rng, 3, n_each) + make(rng, 4, n_each)


# ---- 学習・評価 ---------------------------------------------------------
@torch.no_grad()
def score(model, tok, items, bs=64):
    model.eval()
    ok = 0
    for i in range(0, len(items), bs):
        chunk = items[i:i + bs]
        enc = tok([p for p, _ in chunk], return_tensors="pt", padding=True).to(DEV)
        with torch.autocast(DEV, dtype=torch.bfloat16):
            out = model.generate(**enc, max_new_tokens=8, do_sample=False, pad_token_id=tok.pad_token_id)
        for (p, ans), seq in zip(chunk, out):
            text = tok.decode(seq[enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
            digits = ""
            for ch in text:
                if ch.isdigit():
                    digits += ch
                else:
                    break
            ok += digits == ans
    return ok / len(items)


def train_branch(base, tok, data, steps, lr, seed):
    """基準モデルのコピーにLoRAを付けて学習し、差分(delta)だけを返す。"""
    torch.manual_seed(seed)
    m = copy.deepcopy(base)
    m = get_peft_model(m, LoraConfig(r=8, lora_alpha=16, target_modules=TARGETS, lora_dropout=0.0, task_type="CAUSAL_LM"))
    opt = torch.optim.AdamW([p for p in m.parameters() if p.requires_grad], lr=lr)
    rng = random.Random(seed)
    m.train()
    for step in range(steps):
        batch = rng.sample(data, 16)
        ids, labels = [], []
        for p, a in batch:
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
    # LoRAの差分 ΔW = (alpha/r) * B @ A を取り出す
    delta = {}
    for name, mod in m.named_modules():
        if hasattr(mod, "lora_A") and "default" in mod.lora_A:
            w = (mod.lora_B["default"].weight @ mod.lora_A["default"].weight) * mod.scaling["default"]
            delta[name.replace("base_model.model.", "") + ".weight"] = w.detach().float().cpu()
    del m, opt
    torch.cuda.empty_cache()
    return delta, loss.item()


def apply(base, deltas, weights):
    """基準モデルに差分の重み付き和を足した新しいモデルを返す。"""
    m = copy.deepcopy(base)
    sd = dict(m.named_parameters())
    for key in deltas[0]:
        tot = sum(w * d[key] for d, w in zip(deltas, weights)).to(DEV)
        sd[key].data += tot.to(sd[key].dtype)
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--warm", type=int, default=25)
    a = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(a.model, padding_side="left")
    tok.pad_token = tok.pad_token or tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(a.model, dtype=torch.float32, use_kernels=False).to(DEV)
    sel_set, test_set = eval_set(1001, 50), eval_set(2002, 100)  # 選択用と最終テストは別
    kinds = ["A_2桁", "B_3桁", "C_4桁", "D_不正解データ"]
    log = {"args": vars(a), "rounds": []}

    # 共通の準備: 出力形式だけ教える(ごく短く)。以降はこれを「基準モデル」とする
    pre = score(base, tok, sel_set)
    d0, _ = train_branch(base, tok, node_data("W_準備", 7, 400), a.warm, a.lr, seed=7)
    base = apply(base, [d0], [1.0])
    print(f"[準備前] 選択用 {pre:.3f}", flush=True)
    s0 = (score(base, tok, sel_set), score(base, tok, test_set))
    print(f"[開始] 選択用 {s0[0]:.3f} / テスト {s0[1]:.3f}", flush=True)
    log["start"] = {"sel": s0[0], "test": s0[1]}
    cur_sel = s0[0]

    for r in range(1, a.rounds + 1):
        t0 = time.time()
        branches = []
        for i, k in enumerate(kinds):
            data = node_data(k, seed=r * 100 + i, n=a.n)
            delta, loss = train_branch(base, tok, data, a.steps, a.lr, seed=r * 100 + i)
            m = apply(base, [delta], [1.0])
            sel = score(m, tok, sel_set)
            del m
            torch.cuda.empty_cache()
            branches.append({"node": k, "delta": delta, "sel": sel, "loss": loss})
            print(f"  r{r} {k}: loss {loss:.3f}  選択用 {sel:.3f} (基準比 {sel - cur_sel:+.3f})", flush=True)

        winners = [b for b in branches if b["sel"] > cur_sel]
        winners.sort(key=lambda b: -b["sel"])
        rec = {"round": r, "branches": [{k: b[k] for k in ("node", "sel", "loss")} for b in branches],
               "winners": [b["node"] for b in winners]}
        if winners:
            gain = [b["sel"] - cur_sel for b in winners]
            w = [g / sum(gain) for g in gain]  # 改善幅に比例した重みで統合(重み和=1)
            cand = {}
            cand["mean"] = apply(base, [b["delta"] for b in winners], w)
            cand["sum"] = apply(base, [b["delta"] for b in winners], [1.0] * len(winners))  # 加算(task arithmetic)
            res = {name: score(m, tok, sel_set) for name, m in cand.items()}
            best = max(res, key=res.get)
            print(f"  r{r} 統合: 勝者={rec['winners']} 平均 {res['mean']:.3f} / 加算 {res['sum']:.3f} → {best}", flush=True)
            rec["merge"] = res
            if res[best] > cur_sel:
                base = cand[best]
                cur_sel = res[best]
            cand.clear()
            torch.cuda.empty_cache()
        else:
            print(f"  r{r} 改善した枝なし。基準を据え置き", flush=True)
        t = score(base, tok, test_set)
        rec["sel_after"], rec["test_after"], rec["sec"] = cur_sel, t, round(time.time() - t0)
        print(f"[r{r} 終了] 選択用 {cur_sel:.3f} / テスト {t:.3f}  ({rec['sec']}s)", flush=True)
        log["rounds"].append(rec)

    Path("results").mkdir(exist_ok=True)
    Path("results/last.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
