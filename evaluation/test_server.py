import json
import os
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server as sv  # noqa: E402
from eth_account import Account  # noqa: E402
from eth_utils import keccak, to_checksum_address  # noqa: E402

S = [to_checksum_address("0x" + str(i) * 40) for i in range(1, 5)]


class FakeChain:
    pool = to_checksum_address("0x" + "ab" * 20)

    def __init__(self):
        self.hashes = {}  # (tid, solver) -> hash
        self.deadline, self.status, self.now_ts = 100, 0, 200

    def chain_id(self): return 31337
    def now(self): return self.now_ts
    def task(self, tid): return {"creator": S[0], "deadline": self.deadline, "status": self.status, "n": len(self.solvers(tid))}
    def result_hash(self, tid, s): return self.hashes.get((tid, s), b"\0" * 32)
    def solvers(self, tid): return [s for (t, s) in self.hashes if t == tid]  # チェックサム形式


class T(unittest.TestCase):
    def setUp(self):
        self.chain = FakeChain()
        self.acct = Account.create()
        st = sv.State(self.chain, self.acct.key)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), sv.make_handler(st, "http://x"))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()

    def post(self, path, obj):
        r = Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(obj).encode(), {"Content-Type": "application/json"})
        try:
            with urlopen(r) as x:
                return x.status, json.load(x)
        except HTTPError as e:
            return e.code, json.load(e)

    def submit(self, solver, text):
        self.chain.hashes[(0, solver)] = keccak(text=text)

    def test_full_flow_and_winner(self):
        for s, t in zip(S, ["The cat", "dog", "The cat sleeps", "x"]):
            self.submit(s, t)
        self.post("/task", {"task_id": 0, "answer": "The cat sleeps"})
        for s, t in zip(S[:3], ["The cat", "dog", "The cat sleeps"]):
            self.assertEqual(self.post("/reveal", {"task_id": 0, "solver": s.lower(), "text": t})[0], 200)
        code, out = self.post("/finalize", {"task_id": 0})
        self.assertEqual(code, 200)
        self.assertEqual(out["winners"], [S[2]])  # 4人 -> 枠1、完全一致が当選
        self.assertEqual(out["scores"][S[3]], 0.0)  # 未開示は0点

    def test_reveal_hash_mismatch_rejected(self):
        self.submit(S[0], "real")
        self.assertEqual(self.post("/reveal", {"task_id": 0, "solver": S[0], "text": "fake"})[0], 400)
        self.assertEqual(self.post("/reveal", {"task_id": 0, "solver": S[1], "text": "x"})[0], 400)  # 未提出者

    def test_finalize_guards(self):
        self.submit(S[0], "a")
        self.assertEqual(self.post("/finalize", {"task_id": 0})[0], 400)  # 正解未登録
        self.post("/task", {"task_id": 0, "answer": "a"})
        self.chain.now_ts = 50
        self.assertEqual(self.post("/finalize", {"task_id": 0})[0], 400)  # 締切前
        self.chain.now_ts, self.chain.status = 200, 1
        self.assertEqual(self.post("/finalize", {"task_id": 0})[0], 400)  # 確定済み

    def test_bad_requests(self):
        self.assertEqual(self.post("/task", {"task_id": 0, "answer": "a", "task_type": "evil"})[0], 400)
        self.assertEqual(self.post("/task", {"answer": "a"})[0], 400)
        self.assertEqual(self.post("/nope", {"task_id": 0})[0], 404)
        self.submit(S[0], "a")
        self.assertEqual(self.post("/reveal", {"task_id": 0, "solver": S[0], "text": "a" * 5000})[0], 400)


if __name__ == "__main__":
    unittest.main()
