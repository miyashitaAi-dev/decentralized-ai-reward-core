ローカル専用の確認画面(ビルド不要)。

    npx hardhat node                                            # 1つ目の端末
    npx hardhat run scripts/deploy.js --network localhost       # frontend/deployment.json が作られる
    cd frontend && python -m http.server 8780 --bind 127.0.0.1  # → http://127.0.0.1:8780/

Hardhatの開発用アカウント(公開されている鍵)で操作する。実ウォレットや実資金は使わない。
RoundPool(ラウンド制)の状況は `rounds.html` で見られる(閲覧のみ)。`npx hardhat node` を起動したまま `npx hardhat run scripts/demo_round.js --network localhost` を実行すると `round_deployment.json` が作られ、デモの進行が画面に出る。

確定(finalize)には評価器の署名が必要。`EVALUATOR_KEY=<評価者アカウント(deployで#1)の鍵> python evaluation/server.py --pool <poolアドレス>` を起動しておくと、画面の「採点して確定」で行える(出題時に正解、提出時に本文を評価器へ送る)。鍵は環境変数のみで、ファイルには書かない。
