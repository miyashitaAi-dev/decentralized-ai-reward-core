"""評価者。採点して上位を選び、TaskRewardPool.finalize 用の署名を作る。

入力(JSON, 標準入力):
{
  "chain_id": 31337, "pool": "0x...", "task_id": 0,
  "task_type": "text", "answer": "正解",
  "submissions": {"0xSolver...": "解答", ...}
}
出力(JSON): {"winners": [...], "weights": [...], "signature": "0x...", "scores": {...}}

署名鍵は環境変数 EVALUATOR_KEY からだけ読む(ファイルやログには出さない)。
"""
import json
import os
import sys

from eth_abi import encode
from eth_account import Account
from eth_account.messages import encode_defunct
from eth_utils import keccak, to_checksum_address

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from score_evaluator import compute_score  # noqa: E402

WINNER_PERCENT = 30  # コントラクトの WINNER_PERCENT と一致させる


def max_winners(n):
    k = n * WINNER_PERCENT // 100
    return k if k else 1


def pick_winners(scores):
    """scores: {addr: float}。0点は除外。同点はアドレス順で決定的に。重みは点数x100の整数。"""
    ranked = sorted(((a, s) for a, s in scores.items() if s > 0), key=lambda x: (-x[1], x[0].lower()))
    top = ranked[: max_winners(len(scores))]
    return [a for a, _ in top], [int(round(s * 100)) for _, s in top]


def digest(chain_id, pool, task_id, winners, weights):
    """コントラクトの resultDigest と同じ: keccak(abi.encode(chainid, pool, id, winners, weights))。"""
    data = encode(
        ["uint256", "address", "uint256", "address[]", "uint256[]"],
        [chain_id, to_checksum_address(pool), task_id, winners, weights],
    )
    return keccak(data)


def evaluate(job, key, unrevealed=()):
    """unrevealed: 本文が開示されていない提出者(0点。当選枠の人数には数える)。"""
    skip = {to_checksum_address(a) for a in unrevealed}
    scores = {
        to_checksum_address(a): (0.0 if to_checksum_address(a) in skip else compute_score(job["answer"], p, job.get("task_type", "text")))
        for a, p in job["submissions"].items()
    }
    winners, weights = pick_winners(scores)
    if not winners:
        return {"winners": [], "weights": [], "signature": None, "scores": scores}
    d = digest(job["chain_id"], job["pool"], job["task_id"], winners, weights)
    sig = Account.sign_message(encode_defunct(primitive=d), private_key=key).signature.hex()
    return {"winners": winners, "weights": weights, "signature": "0x" + sig.removeprefix("0x"), "scores": scores}


def main():
    key = os.environ.get("EVALUATOR_KEY")
    if not key:
        sys.exit("環境変数 EVALUATOR_KEY が未設定です")
    print(json.dumps(evaluate(json.load(sys.stdin), key), ensure_ascii=False))


if __name__ == "__main__":
    main()
