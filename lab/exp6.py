"""同じ種・同じデータで再学習すると、差分は一致するか(同じPC内)。"""
import hashlib
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from exp import DEV, train_branch
from exp3 import data

M = "Qwen/Qwen2.5-0.5B-Instruct"
tok = AutoTokenizer.from_pretrained(M, padding_side="left")
tok.pad_token = tok.pad_token or tok.eos_token
base = AutoModelForCausalLM.from_pretrained(M, dtype=torch.float32, use_kernels=False).to(DEV)
items = data("add", 300, 2000)


def run():
    d, _ = train_branch(base, tok, items, 100, 2e-4, seed=300)
    return d


def same(a, b):
    exact = all(torch.equal(a[k], b[k]) for k in a)
    mx = max((a[k] - b[k]).abs().max().item() for k in a)
    rel = (torch.cat([(a[k] - b[k]).flatten() for k in a]).norm() / torch.cat([a[k].flatten() for k in a]).norm()).item()
    return exact, mx, rel


a, b = run(), run()
print("通常: 完全一致 %s / 最大差 %.2e / 相対差 %.2e" % same(a, b), flush=True)
torch.use_deterministic_algorithms(True, warn_only=True)
import os
c, d = run(), run()
print("決定的モード: 完全一致 %s / 最大差 %.2e / 相対差 %.2e" % same(c, d), flush=True)
