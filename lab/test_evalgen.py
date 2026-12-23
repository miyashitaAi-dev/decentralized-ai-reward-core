import unittest

import evalgen as E

AUDIT = "0x" + "ab" * 32


class T(unittest.TestCase):
    def test_keccak_vectors(self):
        self.assertEqual(E.keccak256(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(E.keccak256(b"abc").hex(), "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45")
        self.assertEqual(E.keccak256(b"a" * 200).hex(), E.keccak256(b"a" * 200).hex())  # 複数ブロック(136超)でも動く

    def test_seed_deterministic_and_separated(self):
        s = E.derive_eval_seed(AUDIT, 1, "v1")
        self.assertEqual(s, E.derive_eval_seed(AUDIT, 1, "v1"))
        self.assertNotEqual(s, E.derive_eval_seed(AUDIT, 2, "v1"))
        self.assertNotEqual(s, E.derive_eval_seed(AUDIT, 1, "v2"))
        self.assertNotEqual(s, E.derive_eval_seed("0x" + "cd" * 32, 1, "v1"))
        a, b = "0x" + "11" * 20, "0x" + "22" * 20
        self.assertNotEqual(E.derive_validator_seed(s, a), E.derive_validator_seed(s, b))

    def test_generate_reproducible_and_fresh(self):
        spec = E.SPECS["nonsense_label_v1"]
        x = E.generate(spec, 7, 100)
        self.assertEqual(x, E.generate(spec, 7, 100))
        y = E.generate(spec, 8, 100)
        self.assertLess(len({p["q"] for p in x} & {p["q"] for p in y}), 10)  # 別の種ではほぼ重ならない

    def test_balanced_labels(self):
        items = E.generate(E.SPECS["nonsense_label_v1"], 3, 100)
        self.assertEqual(len(items), 100)
        self.assertAlmostEqual(E.const_baseline(items), 0.25)

    def test_exclude(self):
        spec = E.SPECS["nonsense_label_v1"]
        pub = E.generate(spec, 1, 50)
        priv = E.generate(spec, 1, 50, exclude=[p["q"] for p in pub])
        self.assertFalse({p["q"] for p in pub} & {p["q"] for p in priv})

    def test_arith_answers_positive(self):
        items = E.generate(E.SPECS["arith_word_v1"], 5, 30)
        self.assertEqual(len(items), 30)
        self.assertTrue(all(p["a"] > 0 for p in items))

    def test_spec_hash_changes(self):
        s = dict(E.SPECS["nonsense_label_v1"])
        h = E.spec_hash(s)
        s["len"] = [3, 5]
        self.assertNotEqual(h, E.spec_hash(s))

    def test_score(self):
        items = E.generate(E.SPECS["nonsense_label_v1"], 3, 100)
        r = E.score(25, items)  # 当て推量=0点
        self.assertAlmostEqual(r["chance_corrected"], 0.0)
        r = E.score(100, items)
        self.assertAlmostEqual(r["chance_corrected"], 1.0)
        self.assertLess(r["lower"], 1.0)


if __name__ == "__main__":
    unittest.main()
