// ローカルで一周するデモ: 出題 → LLMノードが解答 → 提出 → 評価・署名 → 確定 → 受け取り。
// 実行: npx hardhat run scripts/demo.js           (Ollama使用)
//       DEMO_MOCK=1 npx hardhat run scripts/demo.js (LLMなし)
// ローカル(hardhat内蔵チェーン)専用。
const hre = require("hardhat");
const { spawnSync } = require("child_process");
const path = require("path");
const fs = require("fs");

const ROOT = path.join(__dirname, "..");
const PY = [path.join(ROOT, ".venv", "Scripts", "python.exe"), path.join(ROOT, ".venv", "bin", "python")].find(fs.existsSync);
const MOCK = !!process.env.DEMO_MOCK;

const QUESTION = "次の日本語を英語に訳してください: 猫は庭で昼寝をしている。";
const ANSWER = "The cat is taking a nap in the garden.";
const NODES = MOCK
  ? [["node-A", null, "The cat is napping in the garden."], ["node-B", null, "A dog runs."],
     ["node-C", null, "The cat is taking a nap in the garden."], ["node-D", null, "garden"]]
  : [["gemma2:9b"], ["qwen3:14b"], ["qwen2.5-coder:7b"], ["qwen2.5vl:7b"]].map(([m]) => [m, m, null]);

function py(args, opts = {}) {
  const r = spawnSync(PY, ["-I", ...args], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1", ...(opts.env || {}) }, input: opts.input });
  if (r.status !== 0) throw new Error(r.stderr || "python failed");
  return r.stdout.trim();
}

async function main() {
  if (hre.network.name !== "hardhat") throw new Error("ローカル専用です");
  const { ethers } = hre;
  const [creator, , ...solvers] = await ethers.getSigners();
  const evalWallet = ethers.Wallet.createRandom();
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("TaskRewardPool")).deploy(token, evalWallet.address);
  const R = ethers.parseEther("1000");
  await token.mint(creator.address, R);
  await token.approve(pool, R);
  const now = (await ethers.provider.getBlock("latest")).timestamp;
  await pool.createTask(QUESTION, R, now + 3600);
  console.log(`出題: ${QUESTION}\n報酬: 1000 TRT をエスクロー\n`);

  const offchain = {}; // 解答の本文(チェーンにはハッシュだけ)
  for (let i = 0; i < NODES.length; i++) {
    const [name, model, mock] = NODES[i];
    const t0 = Date.now();
    const text = mock !== null && model === null
      ? py([path.join(ROOT, "solver", "solver.py"), "--mock", mock])
      : py([path.join(ROOT, "solver", "solver.py"), "--model", model, "--prompt", QUESTION]);
    offchain[solvers[i].address] = text;
    await pool.connect(solvers[i]).submit(0, ethers.id(text));
    console.log(`[${name}] (${((Date.now() - t0) / 1000).toFixed(1)}s) ${text}`);
  }

  await hre.network.provider.send("evm_increaseTime", [3601]);
  await hre.network.provider.send("evm_mine");

  // 評価者は、提出ハッシュと本文が一致するものだけを採点する
  const valid = {};
  for (const [a, text] of Object.entries(offchain)) {
    if ((await pool.resultHashOf(0, a)) === ethers.id(text)) valid[a] = text;
  }
  const job = { chain_id: Number((await ethers.provider.getNetwork()).chainId), pool: await pool.getAddress(),
                task_id: 0, task_type: "text", answer: ANSWER, submissions: valid };
  const out = JSON.parse(py([path.join(ROOT, "evaluation", "evaluator.py")], { input: JSON.stringify(job), env: { EVALUATOR_KEY: evalWallet.privateKey } }));

  console.log("\n採点:");
  for (const [a, s] of Object.entries(out.scores)) console.log(`  ${NODES[solvers.findIndex((x) => x.address === a)][0]}: ${s}`);
  if (!out.winners.length) { console.log("当選者なし → 出題者が返金可能"); return; }

  await pool.finalize(0, out.winners, out.weights, out.signature);
  console.log("\n確定(署名検証OK)。受け取り:");
  for (const w of out.winners) {
    await pool.connect(solvers.find((s) => s.address === w)).claim(0);
    const bal = await token.balanceOf(w);
    console.log(`  ${NODES[solvers.findIndex((x) => x.address === w)][0]}: ${ethers.formatEther(bal)} TRT`);
  }
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
