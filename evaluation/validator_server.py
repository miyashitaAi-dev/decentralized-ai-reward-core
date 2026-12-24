"""検証役サーバー(RoundPool 用・ローカル専用)。

自分の鍵(環境変数 VALIDATOR_KEY)を持ち、提案を自分で再計算して、
一致したときだけ finalize の署名を返す。署名する値は「提案の重み」そのもの
(コントラクトの署名対象が重みを含むため)。重みは許容幅つきで比べる。
  POST /attest {round, branches, proposal:{winners,newBaseHash}, chain, pool, id, solvers:{name:address}}
  GET  /health -> {address}
計算(GPU)は run_validate(round, branches) に切り出してあり、テストでは差し替える。
"""
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import committee as cm
from eth_account import Account

ROOT = Path(__file__).resolve().parent.parent
LAB = ROOT / "lab"
LAB_PY = LAB / ".venv" / "Scripts" / "python.exe"
WEIGHT_TOL = 0.25  # 重みの相対差の許容(GPUが違うと評価が揺れるため)


TEMPLATE_VERSION = "rounds_v1"  # 評価の課題(rounds.py の TASKS)の版。課題を変えたら上げる


def eval_seed_from(req):
    """auditSeed があれば、評価問題の種を導出する(docs/EVALUATION_SPEC.md)。なければ None(従来の固定の評価)。"""
    seed = req.get("auditSeed")
    if not seed:
        return None
    if str(LAB) not in sys.path:
        sys.path.insert(0, str(LAB))
    import evalgen  # lab/evalgen.py(標準ライブラリだけで動く)
    return evalgen.derive_eval_seed(seed, int(req["id"]), TEMPLATE_VERSION) % (2 ** 31)


def expected_eval_commit():
    """この検証役が実装している評価(TEMPLATE_VERSION)の仕様ハッシュ。ラウンドの evalCommit と一致しなければ署名しない。"""
    if str(LAB) not in sys.path:
        sys.path.insert(0, str(LAB))
    import evalgen
    return evalgen.spec_hash(evalgen.SPECS[TEMPLATE_VERSION])


def run_validate(round_id, branches, eval_seed=None):
    code = "import sys; sys.path.insert(0, '.'); sys.argv=['rounds.py']+sys.argv[1:]; import rounds; rounds.main()"
    r = subprocess.run([str(LAB_PY), "-I", "-c", code, "validate", "--round", str(round_id), "--branches", json.dumps(branches)]
                      + (["--eval-seed", str(eval_seed)] if eval_seed is not None else []),
                       cwd=LAB, capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-500:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def compare(mine, prop, tol=WEIGHT_TOL):
    """(一致するか, 理由)。採用枝・係数・新基準ハッシュは厳密、重みは許容幅つき。"""
    if mine["newBaseHash"] != prop["newBaseHash"]:
        return False, "新しい基準モデルのハッシュが違う"
    a = [(w["name"], w["coef"]) for w in mine["winners"]]
    b = [(w["name"], w["coef"]) for w in prop["winners"]]
    if a != b:
        return False, "採用する枝か係数が違う"
    for m, p in zip(mine["winners"], prop["winners"]):
        if abs(m["weight"] - p["weight"]) > tol * max(m["weight"], p["weight"]):
            return False, f"{m['name']} の重みが許容幅を超えて違う({m['weight']} と {p['weight']})"
    return True, ""


def attest(req, key, validate=run_validate):
    ec = req.get("evalCommit")  # ラウンドが宣言した評価の仕様。自分の実装と違えば、別の評価を採点することになるので署名しない
    if ec and ec.lower() != expected_eval_commit().lower():
        return {"signed": False, "reason": "ラウンドの evalCommit が、この検証役の評価の仕様と一致しない"}
    mine = validate(req["round"], req["branches"], eval_seed_from(req))
    ok, why = compare(mine, req["proposal"])
    if not ok:
        return {"signed": False, "reason": why}
    prop = req["proposal"]
    winners = [req["solvers"][w["name"]] for w in prop["winners"]]
    weights = [w["weight"] for w in prop["winners"]]
    seed = req.get("auditSeed")  # 抜き打ち検査ありのラウンドでは、乱数の種も署名の対象
    d = cm.finalize_digest(req["chain"], req["pool"], req["id"], bytes.fromhex(prop["newBaseHash"][2:]), winners, weights,
                           bytes.fromhex(seed[2:]) if seed else None)
    return {"signed": True, "signer": Account.from_key(key).address, "sig": cm.sign_sorted(d, [key])[0]}


def make_handler(key, validate=run_validate):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path == "/health":
                return self._send(200, {"address": Account.from_key(key).address})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/attest":
                return self._send(404, {"error": "not found"})
            try:
                n = int(self.headers.get("Content-Length", 0))
                self._send(200, attest(json.loads(self.rfile.read(n)), key, validate))
            except Exception as e:  # noqa: BLE001
                self._send(400, {"error": str(e)})
    return H


if __name__ == "__main__":
    k = os.environ.get("VALIDATOR_KEY")
    if not k:
        sys.exit("環境変数 VALIDATOR_KEY が必要です")
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8801
    HTTPServer(("127.0.0.1", port), make_handler(k)).serve_forever()
