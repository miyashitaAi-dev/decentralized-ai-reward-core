"""内容アドレス方式の保管庫(ローカル版)。ファイルはそのsha256をキーに置く。
取り出すときにハッシュを再計算し、違えば拒否する。後でIPFS等に差し替える想定の最小の形。
"""
import hashlib
import shutil
from pathlib import Path

STORE = Path(__file__).parent / "work" / "store"


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "0x" + h.hexdigest()


def put(path, root=STORE):
    h = digest(path)
    root.mkdir(parents=True, exist_ok=True)
    dst = root / h[2:]
    if not dst.exists():
        shutil.copyfile(path, dst)
    return h


def get(h, root=STORE):
    """ハッシュに一致するファイルのパスを返す。無い/改ざんなら例外。"""
    p = root / h[2:]
    if not p.exists():
        raise FileNotFoundError(f"保管庫に {h[:12]}… がありません")
    if digest(p) != h:
        raise ValueError(f"{h[:12]}… の中身がハッシュと一致しません(改ざんか破損)")
    return p
