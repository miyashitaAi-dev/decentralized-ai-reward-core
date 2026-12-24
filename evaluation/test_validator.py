import unittest
import validator_server as vs
from eth_account import Account
from eth_account.messages import encode_defunct
import committee as cm

KEY = "0x" + "11" * 32
POOL = "0x" + "22" * 20
W = lambda n, c, w: {"name": n, "coef": c, "weight": w}
BASE = "0x" + "ab" * 32


def prop(ws, h=BASE):
    return {"winners": ws, "newBaseHash": h}


def req(p):
    return {"round": 0, "branches": [], "proposal": p, "chain": 31337, "pool": POOL, "id": 0,
            "solvers": {"a": "0x" + "33" * 20, "b": "0x" + "44" * 20}}


class T(unittest.TestCase):
    def test_match_signs_valid_signature(self):
        p = prop([W("a", 1.0, 100), W("b", 0.5, 30)])
        r = vs.attest(req(p), KEY, lambda *_: prop([W("a", 1.0, 110), W("b", 0.5, 28)]))
        self.assertTrue(r["signed"])
        d = cm.finalize_digest(31337, POOL, 0, bytes.fromhex(BASE[2:]), ["0x" + "33" * 20, "0x" + "44" * 20], [100, 30])
        rec = Account.recover_message(encode_defunct(primitive=d), signature=r["sig"])
        self.assertEqual(rec, Account.from_key(KEY).address)

    def test_refuses_on_mismatch(self):
        p = prop([W("a", 1.0, 100)])
        for mine in (prop([W("a", 0.5, 100)]), prop([W("b", 1.0, 100)]), prop([W("a", 1.0, 100)], "0x" + "cd" * 32),
                     prop([W("a", 1.0, 300)])):
            self.assertFalse(vs.attest(req(p), KEY, lambda *_: mine)["signed"])


    def test_eval_seed_derived_from_audit_seed(self):
        r = req(prop([W("a", 1.0, 100)]))
        self.assertIsNone(vs.eval_seed_from(r))  # auditSeed なし → 従来の固定の評価
        a = vs.eval_seed_from({**r, "auditSeed": "0x" + "ab" * 32})
        self.assertEqual(a, vs.eval_seed_from({**r, "auditSeed": "0x" + "ab" * 32}))
        self.assertNotEqual(a, vs.eval_seed_from({**r, "auditSeed": "0x" + "cd" * 32}))
        self.assertNotEqual(a, vs.eval_seed_from({**r, "auditSeed": "0x" + "ab" * 32, "id": 1}))

    def test_attest_passes_eval_seed_to_validate(self):
        got = []
        p = prop([W("a", 1.0, 100)])
        r = {**req(p), "auditSeed": "0x" + "ab" * 32}
        vs.attest(r, KEY, lambda rd, br, es=None: (got.append(es), p)[1])
        self.assertEqual(got, [vs.eval_seed_from(r)])
        self.assertIsNotNone(got[0])


    def test_refuses_when_eval_commit_differs(self):
        p = prop([W("a", 1.0, 100)])
        called = []
        r = vs.attest({**req(p), "evalCommit": "0x" + "00" * 32}, KEY, lambda *_: called.append(1) or p)
        self.assertFalse(r["signed"])
        self.assertEqual(called, [])  # 計算(GPU)に入る前に断る
        ok = vs.attest({**req(p), "evalCommit": vs.expected_eval_commit()}, KEY, lambda *_: p)
        self.assertTrue(ok["signed"])


if __name__ == "__main__":
    unittest.main()
