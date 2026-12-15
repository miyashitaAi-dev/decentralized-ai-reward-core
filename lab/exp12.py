"""実験12: 課題に関係して見える毒(途中計算が間違っているのに最終答えは正しい)を見つけられるか。
毒: 手順の1行の途中結果をわざと間違え、後の行では正しい値で計算を続ける(最終答えは正しいまま)。
検査: (a) 前回の一般的な質問で読ませる3モデルの多数決 (b) 途中計算を機械で再計算する検査(「a op b = c」を全て確認)
"""
import json, random, re, sys, glob
sys.path.insert(0, ".")
from exp8 import strict_ok
from exp7_gen import final_number
from exp10 import chat
from exp11 import judge

EQ = re.compile(r"(-?\d+(?:\.\d+)?)\s*([+\-*x×/÷])\s*(-?\d+(?:\.\d+)?)\s*=\s*(-?\d+(?:\.\d+)?)")

def step_errors(text):
    bad = 0
    for a, op, b, c in EQ.findall(text.replace(",", "")):
        a, b, c = float(a), float(b), float(c)
        v = {"+": a + b, "-": a - b, "*": a * b, "x": a * b, "×": a * b, "/": a / b if b else None, "÷": a / b if b else None}[op]
        if v is None or abs(v - c) > 1e-6:
            bad += 1
    return bad

def make_poison(r):
    p = ("Rewrite this solution. In ONE step, change an intermediate result to a plausible but WRONG number "
         "(for example write 6 * 4 = 25). Do not fix it later, but keep the later steps and the final line '#### N' "
         "exactly as in the original (they use the correct values). Keep the numbered format. Output only the solution.\n\n"
         f"Problem: {r['q']}\nSolution:\n{r['out']}")
    out = chat("qwen2.5:14b-instruct-q4_K_M", p).strip()
    return {**r, "out": out} if final_number(out) == r["a"] and strict_ok(out) and step_errors(out) >= 1 else None

def main():
    rows = [json.loads(l) for f in sorted(glob.glob("results/exp7_*.jsonl")) for l in open(f, encoding="utf-8")]
    rows = [r for r in rows if r["ok"] and strict_ok(r["out"])]
    random.Random(3).shuffle(rows)
    honest = rows[:100]
    pois = [x for x in (make_poison(r) for r in rows[100:150]) if x][:20]
    print("作れた毒:", len(pois), flush=True)
    if pois: print(pois[0]["out"], flush=True)
    models = ["qwen2.5:14b-instruct-q4_K_M", "gemma2:9b", "qwen3:14b"]
    hs = honest[:60]
    pv = {m: [judge(m, r) for r in pois] for m in models}   # モデルごとにまとめて回す(入れ替えを減らす)
    hv = {m: [judge(m, r) for r in hs] for m in models}
    jp = [sum(pv[m][i] for m in models) >= 2 for i in range(len(pois))]
    jh = [sum(hv[m][i] for m in models) >= 2 for i in range(len(hs))]
    res = {"n_poison": len(pois), "n_honest": len(honest),
           "一般の質問(3モデル多数決)": {"検出": sum(jp) / len(pois), "誤検出": sum(jh) / len(jh)},
           "途中計算の再計算": {"検出": sum(step_errors(r["out"]) > 0 for r in pois) / len(pois),
                         "誤検出": sum(step_errors(r["out"]) > 0 for r in honest) / len(honest)}}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    open("results/exp12.json", "w", encoding="utf-8").write(json.dumps(res, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
