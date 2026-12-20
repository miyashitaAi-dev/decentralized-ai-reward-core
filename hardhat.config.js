require("@nomicfoundation/hardhat-toolbox");

// 実ネットワーク(テストネット)は、環境変数で渡したときだけ有効になる。鍵はファイルに書かない。
//   SEPOLIA_RPC_URL  : RPC のURL(例: 公開RPCやAlchemy等)
//   DEPLOYER_KEY     : デプロイ用アカウントの秘密鍵(テストネット専用の使い捨て鍵を使うこと)
// メインネットは設定しない(監査前のため)。scripts/deploy_round_testnet.js もメインネットを拒否する。
const accounts = process.env.DEPLOYER_KEY ? [process.env.DEPLOYER_KEY] : [];
const networks = { localhost: { url: "http://127.0.0.1:8545" } };
if (process.env.SEPOLIA_RPC_URL) networks.sepolia = { url: process.env.SEPOLIA_RPC_URL, chainId: 11155111, accounts };

module.exports = {
  solidity: { version: "0.8.24", settings: { evmVersion: "cancun", optimizer: { enabled: true, runs: 200 } } },
  networks,
};
