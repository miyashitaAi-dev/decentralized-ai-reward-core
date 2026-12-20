// テストネットの RoundPool を操作する簡易CLI(検証役・出題者・提出者が使う)。
// 例: ACTION=register POOL=0x... npx hardhat run scripts/pool_cli.js --network sepolia
// 鍵は DEPLOYER_KEY 環境変数(その人自身の使い捨て鍵)。許可リストのチェーンだけ。
const hre = require("hardhat");
const ALLOWED = [31337, 11155111];

async function main() {
  const { ethers } = hre;
  const chainId = Number((await ethers.provider.getNetwork()).chainId);
  if (!ALLOWED.includes(chainId)) throw new Error(`許可していないチェーンです (chainId=${chainId})`);
  const [me] = await ethers.getSigners();
  const pool = await ethers.getContractAt("RoundPool", process.env.POOL, me);
  const token = await ethers.getContractAt("TestToken", await pool.token(), me);
  const E = ethers.parseEther, id = BigInt(process.env.ROUND || 0);
  const act = process.env.ACTION;
  const wait = async (tx) => { const r = await (await tx).wait(); console.log("tx:", r.hash); };

  if (act === "mint") await wait(token.mint(me.address, E(process.env.AMOUNT || "1000"))); // TestToken は誰でも発行できる(テストネット専用)
  else if (act === "register") {
    const need = await pool.validatorStake();
    await wait(token.approve(await pool.getAddress(), need));
    await wait(pool.registerValidator());
  } else if (act === "unregister") await wait(pool.unregisterValidator());
  else if (act === "withdraw") await wait(pool.withdrawValidatorStake());
  else if (act === "draw") await wait(pool.drawAudit(id));
  else if (act === "redraw") await wait(pool.redrawCommittee(id));
  else if (act === "status") {
    const r = await pool.getRound(id);
    console.log({
      chainId, me: me.address, registry: await pool.registry(), committee: await pool.committeeOf(id).catch(() => []),
      status: Number(r.status), submissions: Number(r.submissions), deadline: Number(r.submitDeadline),
      threshold: String(await pool.roundThreshold(id)), staked: String(await pool.staked(me.address)),
    });
  } else throw new Error("ACTION= mint | register | unregister | withdraw | draw | redraw | status");
}
main().catch((e) => { console.error(e); process.exitCode = 1; });
