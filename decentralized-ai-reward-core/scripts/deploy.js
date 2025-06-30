const hre = require("hardhat");

async function main() {
  const tokenAddress = "0xYourDeployedERC20Address";
  const RewardDistributor = await hre.ethers.getContractFactory("RewardDistributor");
  const contract = await RewardDistributor.deploy(tokenAddress);
  await contract.waitForDeployment();
  console.log(`✅ RewardDistributor deployed to: ${contract.target}`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
