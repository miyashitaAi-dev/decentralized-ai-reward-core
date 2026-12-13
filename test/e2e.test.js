// Python評価器(evaluation/evaluator.py)が作った署名を、実際にコントラクトが受け入れるかの結合テスト。
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-toolbox/network-helpers");
const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const PY = path.join(__dirname, "..", ".venv", "Scripts", "python.exe");
const PY_ALT = path.join(__dirname, "..", ".venv", "bin", "python");
const py = fs.existsSync(PY) ? PY : fs.existsSync(PY_ALT) ? PY_ALT : null;

describe("e2e: Python評価器 → TaskRewardPool", function () {
  before(function () { if (!py) this.skip(); });

  it("採点→署名→finalize→claim が通る", async () => {
    const [creator, , ...solvers] = await ethers.getSigners();
    const evalWallet = ethers.Wallet.createRandom(); // 評価者鍵はテストごとに生成(固定鍵は使わない)
    const token = await (await ethers.getContractFactory("TestToken")).deploy();
    const pool = await (await ethers.getContractFactory("TaskRewardPool")).deploy(token, evalWallet.address);
    const R = 1000n * 10n ** 18n;
    await token.mint(creator.address, R);
    await token.approve(pool, R);
    await pool.createTask("猫の翻訳", R, (await time.latest()) + 3600);

    const answers = ["猫は可愛い", "猫はかわいい", "犬は可愛い", "全然ちがう文", "猫は可愛い。", "あ", "猫", "猫は", "かわいい猫", "犬"];
    const submissions = {};
    for (let i = 0; i < 10; i++) {
      await pool.connect(solvers[i]).submit(0, ethers.id(answers[i]));
      submissions[solvers[i].address] = answers[i];
    }
    await time.increase(3601);

    const job = {
      chain_id: Number((await ethers.provider.getNetwork()).chainId),
      pool: await pool.getAddress(), task_id: 0, task_type: "text", answer: "猫は可愛い", submissions,
    };
    const r = spawnSync(py, ["-I", path.join(__dirname, "..", "evaluation", "evaluator.py")], {
      input: JSON.stringify(job), encoding: "utf8", env: { ...process.env, EVALUATOR_KEY: evalWallet.privateKey, PYTHONUTF8: "1" },
    });
    expect(r.status, r.stderr).to.equal(0);
    const out = JSON.parse(r.stdout);
    expect(out.winners.length).to.equal(3); // 10人の30%
    expect(out.winners[0]).to.equal(solvers[0].address); // 完全一致が1位

    await pool.finalize(0, out.winners, out.weights, out.signature);
    let sum = 0n;
    for (const w of out.winners) sum += await pool.claimable(0, w);
    expect(sum).to.equal(R);
    await pool.connect(solvers[0]).claim(0);
    expect(await token.balanceOf(solvers[0].address)).to.be.gt(0n);
  });
});
