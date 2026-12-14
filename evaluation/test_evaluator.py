import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluator as ev  # noqa: E402
from score_evaluator import compute_score  # noqa: E402

A = ["0x" + str(i) * 40 for i in range(1, 8)]


class T(unittest.TestCase):
    def test_scores(self):
        self.assertEqual(compute_score("a", "a"), 100.0)
        self.assertEqual(compute_score([1, 0, 1], [1, 1, 1], "classification"), 66.67)
        self.assertEqual(compute_score([], [], "classification"), 0.0)
        self.assertEqual(compute_score(1, "x", "regression"), 0.0)
        self.assertEqual(compute_score(1, 1, "unknown"), 0.0)

    def test_max_winners_matches_contract(self):
        self.assertEqual([ev.max_winners(n) for n in (1, 3, 10)], [1, 1, 3])

    def test_pick_winners(self):
        s = {A[0]: 50.0, A[1]: 90.0, A[2]: 0.0, A[3]: 70.0, A[4]: 10.0, A[5]: 20.0, A[6]: 30.0}
        w, wt = ev.pick_winners(s)  # 7人 -> 2人
        self.assertEqual(w, [A[1], A[3]])
        self.assertEqual(wt, [9000, 7000])

    def test_zero_score_excluded_and_tie_deterministic(self):
        self.assertEqual(ev.pick_winners({A[0]: 0.0, A[1]: 0.0}), ([], []))
        w, _ = ev.pick_winners({A[1]: 50.0, A[0]: 50.0})
        self.assertEqual(w, [A[0]])

    def test_sign_roundtrip(self):
        from eth_account import Account
        from eth_account.messages import encode_defunct
        acct = Account.create()
        job = {"chain_id": 31337, "pool": "0x" + "ab" * 20, "task_id": 3, "answer": "猫",
               "submissions": {A[0]: "猫", A[1]: "犬"}}
        out = ev.evaluate(job, acct.key)
        d = ev.digest(31337, job["pool"], 3, out["winners"], out["weights"])
        rec = Account.recover_message(encode_defunct(primitive=d), signature=out["signature"])
        self.assertEqual(rec, acct.address)


if __name__ == "__main__":
    unittest.main()


class TestCommittee(unittest.TestCase):
    def test_sorted_and_recoverable(self):
        from eth_account import Account
        from eth_account.messages import encode_defunct
        import committee as cm
        keys = [Account.create().key for _ in range(3)]
        d = cm.finalize_digest(31337, "0x" + "ab" * 20, 0, b"\x01" * 32, [A[0]], [5])
        sigs = cm.sign_sorted(d, keys)
        rec = [int(Account.recover_message(encode_defunct(primitive=d), signature=s), 16) for s in sigs]
        self.assertEqual(rec, sorted(rec))
        self.assertEqual(len(set(rec)), 3)
        self.assertNotEqual(d, cm.slash_digest(31337, "0x" + "ab" * 20, 0, A[0], b"\x02" * 32, A[1]))
