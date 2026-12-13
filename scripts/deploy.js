// ローカル(hardhat node)専用のデプロイ。実ネットワークには使わない。
const hre = require("hardhat");

async function main() {
  if (!["localhost", "hardhat"].includes(hre.network.name)) throw new Error("ローカル専用です");
  const [, evaluator] = await hre.ethers.getSigners(); // 2番目のアカウントを評価者にする
  const token = await (await hre.ethers.getContractFactory("TestToken")).deploy();
  await token.waitForDeployment();
  const pool = await (await hre.ethers.getContractFactory("TaskRewardPool")).deploy(token, evaluator.address);
  await pool.waitForDeployment();
  console.log(JSON.stringify({ token: token.target, pool: pool.target, evaluator: evaluator.address }, null, 2));
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
