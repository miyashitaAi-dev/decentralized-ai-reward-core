"""RoundPool 用: 検証役(委員会)の署名を作る。

各検証役は自分の鍵(環境変数)で、自分で検証した結果にだけ署名する。
署名はアドレスの昇順に並べて渡す(コントラクトが重複を弾くため)。
"""
from eth_abi import encode
from eth_account import Account
from eth_account.messages import encode_defunct
from eth_utils import keccak, to_checksum_address


def finalize_digest(chain_id, pool, round_id, new_base_hash, winners, weights, audit_seed=None):
    """コントラクトの finalizeDigest と同じ。new_base_hash は 32バイト。
    audit_seed(32バイト)を渡すと、抜き打ち検査あり(auditCount>0)の形式で署名する。"""
    if audit_seed is not None:
        wt = encode(["address[]", "uint256[]"], [[to_checksum_address(w) for w in winners], list(weights)])
        data = encode(
            ["uint256", "address", "string", "uint256", "bytes32", "bytes32", "bytes32"],
            [chain_id, to_checksum_address(pool), "FINALIZE_AUDIT", round_id, new_base_hash, keccak(wt), audit_seed],
        )
        return keccak(data)
    data = encode(
        ["uint256", "address", "string", "uint256", "bytes32", "address[]", "uint256[]"],
        [chain_id, to_checksum_address(pool), "FINALIZE", round_id, new_base_hash,
         [to_checksum_address(w) for w in winners], list(weights)],
    )
    return keccak(data)


def slash_digest(chain_id, pool, round_id, solver, evidence_hash, reporter):
    """コントラクトの slashDigest と同じ。"""
    data = encode(
        ["uint256", "address", "string", "uint256", "address", "bytes32", "address"],
        [chain_id, to_checksum_address(pool), "SLASH", round_id, to_checksum_address(solver),
         evidence_hash, to_checksum_address(reporter)],
    )
    return keccak(data)


def sign_sorted(digest, keys):
    """複数の検証役の署名を、署名者アドレスの昇順で返す(0x付きhex)。"""
    signed = []
    for k in keys:
        acct = Account.from_key(k)
        sig = acct.sign_message(encode_defunct(primitive=digest)).signature.hex()
        signed.append((int(acct.address, 16), "0x" + sig.removeprefix("0x")))
    return [s for _, s in sorted(signed)]
