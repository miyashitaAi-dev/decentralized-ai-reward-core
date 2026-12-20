// テストネットへのデプロイ: TestToken + RoundPool(案B: 登録制+抽選委員会)。
// 実行: SEPOLIA_RPC_URL=... DEPLOYER_KEY=... npx hardhat run scripts/deploy_round_testnet.js --network sepolia
// ローカルでの動作確認: npx hardhat run scripts/deploy_round_testnet.js   (hardhat 内蔵)
// メインネットなど、価値のあるチェーンには配備しない(許可リストにあるチェーンだけ)。
const hre = require("hardhat");
const fs = require("fs");
const path = require("path");

const ALLOWED = { 31337: "hardhat/localhost", 11155111: "sepolia" };

async function main() {
  const { ethers } = hre;
  const chainId = Number((await ethers.provider.getNetwork()).chainId);
  if (!ALLOWED[chainId]) throw new Error(`許可していないチェーンです (chainId=${chainId})。テストネットだけに配備できます。`);
  const [deployer] = await ethers.getSigners();
  if (!deployer) throw new Error("DEPLOYER_KEY が設定されていません");

  const E = ethers.parseEther;
  const validatorStake = E(process.env.VALIDATOR_STAKE || "500");
  const auditCount = Number(process.env.AUDIT_COUNT || 2);
  const committeeSize = Number(process.env.COMMITTEE_SIZE || 3);

  console.log(`ネットワーク: ${ALLOWED[chainId]} (chainId ${chainId}) / デプロイ: ${deployer.address}`);
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  await token.waitForDeployment();
  const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, [], 0, validatorStake, auditCount, committeeSize);
  await pool.waitForDeployment();

  const info = {
    network: ALLOWED[chainId], chainId, token: await token.getAddress(), pool: await pool.getAddress(),
    validatorStake: validatorStake.toString(), auditCount, committeeSize, deployer: deployer.address,
    deployedAt: new Date().toISOString(),
  };
  const dir = path.join(__dirname, "..", "deployments");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, `${ALLOWED[chainId].replace("/", "_")}.json`), JSON.stringify(info, null, 2));
  console.log(JSON.stringify(info, null, 2));
  console.log("\n次: 検証役が registerValidator()、出題者が createRound()。手順は docs/REAL_NETWORK.md");
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
