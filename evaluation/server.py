"""評価器のHTTPサーバー(ローカル専用: 127.0.0.1)。

  POST /task      {task_id, answer, task_type}      出題者が正解を登録(評価者のメモリ上のみ)
  POST /reveal    {task_id, solver, text}           解答者が本文を渡す。チェーン上のハッシュと一致したものだけ受理
  POST /finalize  {task_id}                         締切後、採点して finalize 用の署名つき結果を返す
  GET  /health

署名鍵は環境変数 EVALUATOR_KEY のみ。チェーンはJSON-RPCで読むだけ(送信はしない)。
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluator as ev  # noqa: E402

MAX_BODY = 64 * 1024
MAX_TEXT = 4000


class Chain:
    def __init__(self, rpc, pool):
        self.rpc, self.pool = rpc, to_checksum_address(pool)

    def _rpc(self, method, params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        with urlopen(Request(self.rpc, body, {"Content-Type": "application/json"}), timeout=10) as r:
            out = json.load(r)
        if "error" in out:
            raise RuntimeError(out["error"].get("message", "rpc error"))
        return out["result"]

    def call(self, sig, types, args, out_types):
        data = keccak(text=sig)[:4] + encode(types, args)
        raw = self._rpc("eth_call", [{"to": self.pool, "data": "0x" + data.hex()}, "latest"])
        return decode(out_types, bytes.fromhex(raw[2:]))

    def chain_id(self):
        return int(self._rpc("eth_chainId", []), 16)

    def now(self):
        return int(self._rpc("eth_getBlockByNumber", ["latest", False])["timestamp"], 16)

    def task(self, tid):
        creator, deadline, status, reward, title, n = self.call(
            "getTask(uint256)", ["uint256"], [tid],
            ["address", "uint64", "uint8", "uint256", "string", "uint256"])
        return {"creator": creator, "deadline": deadline, "status": status, "n": n}

    def result_hash(self, tid, solver):
        return self.call("resultHashOf(uint256,address)", ["uint256", "address"], [tid, solver], ["bytes32"])[0]

    def solvers(self, tid):
        return [to_checksum_address(a) for a in self.call("solversOf(uint256)", ["uint256"], [tid], ["address[]"])[0]]


class State:
    def __init__(self, chain, key):
        self.chain, self.key = chain, key
        self.tasks = {}    # tid -> {answer, task_type}
        self.reveals = {}  # tid -> {solver: text}


def make_handler(state, origin):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self):
            if self.path == "/health":
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                if n > MAX_BODY:
                    return self._send(413, {"error": "too large"})
                req = json.loads(self.rfile.read(n) or b"{}")
                tid = int(req["task_id"])
                if self.path == "/task":
                    ans, tt = req["answer"], req.get("task_type", "text")
                    if tt not in ("text", "classification", "regression"):
                        return self._send(400, {"error": "bad task_type"})
                    state.tasks[tid] = {"answer": ans, "task_type": tt}
                    return self._send(200, {"ok": True})
                if self.path == "/reveal":
                    solver, text = to_checksum_address(req["solver"]), str(req["text"])
                    if len(text) > MAX_TEXT:
                        return self._send(400, {"error": "text too long"})
                    h = state.chain.result_hash(tid, solver)
                    if h == b"\0" * 32 or h != keccak(text=text):
                        return self._send(400, {"error": "ハッシュが提出内容と一致しません"})
                    state.reveals.setdefault(tid, {})[solver] = text
                    return self._send(200, {"ok": True})
                if self.path == "/finalize":
                    t = state.chain.task(tid)
                    if t["status"] != 0:
                        return self._send(400, {"error": "確定済みまたは返金済みです"})
                    if state.chain.now() < t["deadline"]:
                        return self._send(400, {"error": "締切前です"})
                    cfg = state.tasks.get(tid)
                    if not cfg:
                        return self._send(400, {"error": "正解が未登録です"})
                    revealed = state.reveals.get(tid, {})
                    # 未開示の提出者は0点として扱う(枠の計算は全提出者数で行う)
                    subs = {a: revealed.get(a, "") for a in state.chain.solvers(tid)}
                    job = {"chain_id": state.chain.chain_id(), "pool": state.chain.pool, "task_id": tid,
                           "task_type": cfg["task_type"], "answer": cfg["answer"], "submissions": subs}
                    out = ev.evaluate(job, state.key, unrevealed={a for a in subs if a not in revealed})
                    return self._send(200, out)
                self._send(404, {"error": "not found"})
            except (KeyError, ValueError, TypeError) as e:
                self._send(400, {"error": f"bad request: {e}"})
            except Exception as e:  # noqa: BLE001
                self._send(500, {"error": str(e)})

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", default="http://127.0.0.1:8545")
    ap.add_argument("--pool", required=True)
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--origin", default="http://127.0.0.1:8780")
    a = ap.parse_args()
    key = os.environ.get("EVALUATOR_KEY")
    if not key:
        sys.exit("環境変数 EVALUATOR_KEY が未設定です")
    state = State(Chain(a.rpc, a.pool), key)
    print(f"evaluator listening on 127.0.0.1:{a.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(state, a.origin)).serve_forever()


if __name__ == "__main__":
    main()
