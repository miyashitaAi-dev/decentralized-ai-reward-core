// ローカル(hardhat node)専用のデプロイ。実ネットワークには使わない。
const hre = require("hardhat");

async function main() {
  if (!["localhost", "hardhat"].includes(hre.network.name)) throw new Error("ローカル専用です");
  const [, evaluator] = await hre.ethers.getSigners(); // 2番目のアカウントを評価者にする
  const token = await (await hre.ethers.getContractFactory("TestToken")).deploy();
  await token.waitForDeployment();
  const pool = await (await hre.ethers.getContractFactory("TaskRewardPool")).deploy(token, evaluator.address);
  await pool.waitForDeployment();
  const info = { token: token.target, pool: pool.target, evaluator: evaluator.address, rpc: "http://127.0.0.1:8545" };
  const fs = require("fs"), path = require("path");
  const art = await hre.artifacts.readArtifact("TaskRewardPool");
  const dir = path.join(__dirname, "..", "frontend");
  fs.writeFileSync(path.join(dir, "deployment.json"), JSON.stringify({ ...info, poolAbi: art.abi, tokenAbi: (await hre.artifacts.readArtifact("TestToken")).abi }, null, 2));
  console.log(JSON.stringify(info, null, 2));
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
