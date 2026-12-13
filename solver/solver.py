"""解答者ノード。ローカルのOllamaで問題に答える(外部APIは使わない)。

使い方: python solver.py --model gemma2:9b --prompt "..."
        python solver.py --mock "固定の解答"     # LLMなしの動作確認用
標準出力に解答だけを出す。
"""
import argparse
import json
import sys
import urllib.request

OLLAMA = "http://127.0.0.1:11434/api/chat"


def ask(model, prompt, temperature=0.2, timeout=300):
    body = {
        "model": model, "stream": False, "think": False,
        "options": {"temperature": temperature, "num_predict": 200},
        "messages": [
            {"role": "system", "content": "指示された内容だけを、余計な説明なしで1文で答えてください。"},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(OLLAMA, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["message"]["content"].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--prompt")
    ap.add_argument("--mock")
    a = ap.parse_args()
    if a.mock is not None:
        print(a.mock)
        return
    if not (a.model and a.prompt):
        sys.exit("--model と --prompt が必要です")
    sys.stdout.reconfigure(encoding="utf-8")
    print(ask(a.model, a.prompt).replace("\n", " "))


if __name__ == "__main__":
    main()
