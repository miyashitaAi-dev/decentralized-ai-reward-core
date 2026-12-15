"""提案A(検証できる作業だけを分散する)の実験: 部品。

文章題を作り(正解は計算で決まる)、複数の「ノード」(ここではローカルのOllamaモデル)に解かせ、
最後の答えが正しいものだけを「検証済み」として集める。
"""
import json
import random
import re
import sys
import time
import urllib.request
from pathlib import Path

OLLAMA = "http://127.0.0.1:11434"
NAMES = ["Ann", "Ben", "Chloe", "Dan", "Eva", "Finn", "Gina", "Hugo"]
ITEMS = ["apples", "marbles", "stickers", "cookies", "pencils", "coins", "cards", "books"]


def problem(rng):
    """2〜3手の文章題を1つ作る。(問題文, 正解の整数)"""
    n, it = rng.choice(NAMES), rng.choice(ITEMS)
    kind = rng.randrange(5)
    a, b, c = rng.randint(12, 60), rng.randint(2, 9), rng.randint(2, 9)
    if kind == 0:
        return f"{n} has {a} {it}. {n} buys {b} packs with {c} {it} in each pack, then gives away {rng.randint(1, a)} {it}. How many {it} does {n} have now?", None
    if kind == 1:
        total = b * c * rng.randint(2, 6)
        return f"{n} has {total} {it} and puts them equally into {b} boxes. Then {n} takes {c} {it} out of one box. How many {it} are left in that box?", None
    if kind == 2:
        total = a + b * c
        f = rng.choice([d for d in (2, 3, 4, 5, 6) if total % d == 0] or [1])
        return f"{n} has {a} {it}. On each of {b} days, {n} gets {c} more {it}. Then {n} shares all of them equally among {f} friends and keeps one share. How many {it} does {n} keep?", None
    if kind == 3:
        x = rng.randint(2, 12)
        return f"{n} had {a} {it}, lost {x}, then found {b} bags of {c} {it} each. How many {it} does {n} have in total?", None
    k = rng.randint(2, 4)
    return f"A shop sells {it} at {b} coins each. {n} buys {c} of them and pays with a {b * c + k * 10}-coin note. How many coins of change does {n} get?", None


def solve(text):
    """問題文から正解を計算する(問題を作る側だけが持つ答え)。"""
    nums = [int(x) for x in re.findall(r"\d+", text)]
    if text.startswith("A shop"):
        b, c, note = nums[0], nums[1], nums[2]
        return note - b * c
    if "puts them equally" in text:
        total, boxes, out = nums[0], nums[1], nums[2]
        return total // boxes - out
    if "On each of" in text:
        a, days, per, friends = nums[0], nums[1], nums[2], nums[3]
        return (a + days * per) // friends
    if "lost" in text:
        a, lost, bags, per = nums[0], nums[1], nums[2], nums[3]
        return a - lost + bags * per
    a, packs, per, given = nums[0], nums[1], nums[2], nums[3]
    return a + packs * per - given


def make_set(seed, n):
    rng = random.Random(seed)
    out = []
    while len(out) < n:
        t, _ = problem(rng)
        try:
            ans = solve(t)
        except Exception:
            continue
        if ans > 0:
            out.append({"q": t, "a": ans})
    return out


def final_number(text):
    m = re.findall(r"####\s*(-?\d+)", text)
    return int(m[-1]) if m else None


INSTR = "Solve the problem step by step in a few short lines. Finish with a last line of the form '#### <integer answer>'.\n\n"


def ask(model, q, temperature=0.3, num_predict=300):
    body = {"model": model, "stream": False, "think": False,
            "messages": [{"role": "user", "content": INSTR + q}],
            "options": {"temperature": temperature, "num_predict": num_predict}}
    req = urllib.request.Request(OLLAMA + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())["message"]["content"].strip()


def collect(model, problems, out_path):
    """1つのノード(モデル)に、全問を解かせる。途中までの結果は再開できる。"""
    done = {}
    if Path(out_path).exists():
        for line in open(out_path, encoding="utf-8"):
            r = json.loads(line)
            done[r["q"]] = r
    with open(out_path, "a", encoding="utf-8") as f:
        for i, p in enumerate(problems):
            if p["q"] in done:
                continue
            t = time.time()
            try:
                txt = ask(model, p["q"])
            except Exception as e:  # noqa: BLE001
                print("ERR", model, e, flush=True)
                continue
            rec = {"node": model, "q": p["q"], "a": p["a"], "out": txt, "ok": final_number(txt) == p["a"]}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            if i % 20 == 0:
                print(model, i, round(time.time() - t, 1), "s", flush=True)


if __name__ == "__main__":
    model, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    collect(model, make_set(11, n), out)
