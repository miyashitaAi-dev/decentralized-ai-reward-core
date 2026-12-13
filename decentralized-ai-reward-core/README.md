# 🧠 Decentralized AI Reward Platform

> **ステータス: 未完成**(実験・PoC の段階。2026-12-13 更新)

分散型AIノードに対してスコア評価に基づき報酬トークンを分配する実験的プラットフォーム。

## 機能概要

- React UIでタスク出題と報酬管理
- Solidityスマートコントラクトで上位評価者にトークン分配
- Web3 (ethers.js) によるウォレット連携

## デプロイ手順

```bash
npm install
npx hardhat compile
npx hardhat run scripts/deploy.js --network localhost
```
