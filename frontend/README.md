ローカル専用の確認画面(ビルド不要)。

    npx hardhat node                                            # 1つ目の端末
    npx hardhat run scripts/deploy.js --network localhost       # frontend/deployment.json が作られる
    cd frontend && python -m http.server 8780 --bind 127.0.0.1  # → http://127.0.0.1:8780/

Hardhatの開発用アカウント(公開されている鍵)で操作する。実ウォレットや実資金は使わない。
確定(finalize)は評価器の署名が必要なのでCLI(scripts/demo.js や evaluation/evaluator.py)で行う。
