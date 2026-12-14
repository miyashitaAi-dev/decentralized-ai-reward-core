import tempfile
import unittest
from pathlib import Path

import store


class T(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root, src = Path(d) / "s", Path(d) / "x.bin"
            src.write_bytes(b"hello")
            h = store.put(src, root)
            self.assertEqual(store.get(h, root).read_bytes(), b"hello")
            (root / h[2:]).write_bytes(b"evil")
            with self.assertRaises(ValueError):
                store.get(h, root)
            with self.assertRaises(FileNotFoundError):
                store.get("0x" + "00" * 32, root)


if __name__ == "__main__":
    unittest.main()
