require("@nomicfoundation/hardhat-toolbox");

// ローカル専用: 実ネットワークの設定は意図的に入れていない。
module.exports = {
  solidity: { version: "0.8.24", settings: { evmVersion: "cancun", optimizer: { enabled: true, runs: 200 } } },
  networks: {
    localhost: { url: "http://127.0.0.1:8545" },
  },
};
