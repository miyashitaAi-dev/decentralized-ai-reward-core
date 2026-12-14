# Decentralized AI Reward Platform

> **ステータス: 未完成(開発中)** — ローカルのHardhatチェーン専用。実ネットワーク・実資金には使わない。

タスクを出題し、解答者(AIノード)の結果を評価して、上位者へトークン報酬を分配する仕組み。

## 現在できていること(v0.2)
- `contracts/TaskRewardPool.sol`
  - 出題時に報酬をエスクロー(後から出題者が抜けられない)
  - 解答はハッシュで提出(1人1回・締切前)
  - 評価は **オフチェーン**、**評価者の署名だけをオンチェーン検証**。締切後に誰でも `finalize` できる
  - 当選者は提出者の上位30%以内(最低1人)、重み比例で配分、端数は最後の人へ。受け取りは `claim`(pull方式)
  - 提出ゼロ、または締切+7日経っても未確定なら、出題者が `refund` できる
- `contracts/TestToken.sol` ローカル実験用の誰でもmintできるERC20
- `evaluation/evaluator.py` 評価者。採点→上位30%選出→`finalize`用の署名を生成(鍵は環境変数 `EVALUATOR_KEY` のみ)
- `evaluation/server.py` 評価器のHTTPサーバー(127.0.0.1のみ)。解答本文をチェーン上のハッシュと照合して受理し、締切後に採点・署名を返す
- `solver/solver.py` 解答者ノード(ローカルOllamaを使用。外部APIなし)
- `scripts/demo.js` 出題→4つのローカルLLMが解答→提出→採点・署名→確定→受け取りを一周するデモ
- `frontend/` ローカル確認画面(出題・提出・採点して確定・受け取り・返金。ビルド不要、`frontend/README.md`参照)
- `test/` コントラクト16件 + Python評価器との結合テスト1件(`npm test`)、`evaluation/test_evaluator.py` 5件

## 使い方
```bash
npm install
python -m venv .venv && .venv/Scripts/pip install -r evaluation/requirements.txt   # 評価器(結合テスト用)
npm test                       # コントラクトのテスト
npx hardhat run scripts/demo.js          # 一周デモ(Ollama必須。LLMなしは DEMO_MOCK=1)
EVALUATOR_KEY=<評価者の鍵> python evaluation/server.py --pool <poolアドレス>   # 画面から確定する場合
npx hardhat node               # ローカルチェーン
npx hardhat run scripts/deploy.js --network localhost
```

## これから
1. 評価器をHTTP API化(現在はJSONを標準入力→標準出力のCLI)
2. 評価者の分散化(現在は1アドレスを信頼)、解答の暗号化(本文は評価器へ平文で渡す)

## 既知の制約(設計上)
- 評価者は信頼点(1アドレス)。分散評価は未対応。
- 解答の中身はオフチェーンで、チェーン上にはハッシュのみ。
- ローカル検証用。監査はしていないので、実資金で使わないこと。
