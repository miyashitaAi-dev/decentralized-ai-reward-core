const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time, loadFixture } = require("@nomicfoundation/hardhat-toolbox/network-helpers");

const R = 1000n * 10n ** 18n;
const H = (s) => ethers.id(s);

async function setup() {
  const [creator, evaluator, ...solvers] = await ethers.getSigners();
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("TaskRewardPool")).deploy(token, evaluator.address);
  await token.mint(creator.address, R * 10n);
  await token.connect(creator).approve(pool, R * 10n);
  const deadline = (await time.latest()) + 3600;
  return { creator, evaluator, solvers, token, pool, deadline };
}

async function sign(pool, evaluator, id, winners, weights) {
  const digest = await pool.resultDigest(id, winners, weights);
  return evaluator.signMessage(ethers.getBytes(digest));
}

async function withSubs(n) {
  const c = await loadFixture(setup);
  await c.pool.createTask("t", R, c.deadline);
  for (let i = 0; i < n; i++) await c.pool.connect(c.solvers[i]).submit(0, H("r" + i));
  return c;
}

describe("TaskRewardPool", () => {
  it("出題で報酬がエスクローされる", async () => {
    const { pool, token, creator, deadline } = await loadFixture(setup);
    await expect(pool.createTask("t", R, deadline)).to.emit(pool, "TaskCreated");
    expect(await token.balanceOf(pool)).to.equal(R);
    expect(await token.balanceOf(creator)).to.equal(R * 9n);
  });

  it("不正な出題(報酬0/過去の締切/題名なし)は拒否", async () => {
    const { pool, deadline } = await loadFixture(setup);
    await expect(pool.createTask("t", 0, deadline)).to.be.revertedWithCustomError(pool, "BadArgs");
    await expect(pool.createTask("t", R, 1)).to.be.revertedWithCustomError(pool, "BadArgs");
    await expect(pool.createTask("", R, deadline)).to.be.revertedWithCustomError(pool, "BadArgs");
  });

  it("提出は1人1回・締切前のみ", async () => {
    const { pool, solvers } = await withSubs(1);
    await expect(pool.connect(solvers[0]).submit(0, H("x"))).to.be.revertedWithCustomError(pool, "AlreadySubmitted");
    await expect(pool.connect(solvers[1]).submit(0, ethers.ZeroHash)).to.be.revertedWithCustomError(pool, "BadArgs");
    await time.increase(3601);
    await expect(pool.connect(solvers[1]).submit(0, H("y"))).to.be.revertedWithCustomError(pool, "TooLate");
  });

  it("当選枠は30%(最低1人)", async () => {
    const { pool } = await loadFixture(setup);
    expect(await pool.maxWinners(1)).to.equal(1);
    expect(await pool.maxWinners(3)).to.equal(1);
    expect(await pool.maxWinners(10)).to.equal(3);
  });

  it("確定→重み比例で配分→claimで受け取り(合計は報酬と一致)", async () => {
    const { pool, token, evaluator, solvers } = await withSubs(10);
    await time.increase(3601);
    const w = [solvers[2].address, solvers[5].address, solvers[7].address];
    const wt = [50n, 30n, 20n];
    const sig = await sign(pool, evaluator, 0, w, wt);
    await expect(pool.finalize(0, w, wt, sig)).to.emit(pool, "Finalized");
    expect(await pool.claimable(0, w[0])).to.equal(R / 2n);
    expect(await pool.claimable(0, w[1])).to.equal((R * 3n) / 10n);
    expect(await pool.claimable(0, w[2])).to.equal(R / 5n);
    await pool.connect(solvers[2]).claim(0);
    expect(await token.balanceOf(w[0])).to.equal(R / 2n);
    await expect(pool.connect(solvers[2]).claim(0)).to.be.revertedWithCustomError(pool, "NothingToClaim");
    await expect(pool.connect(solvers[0]).claim(0)).to.be.revertedWithCustomError(pool, "NothingToClaim");
  });

  it("端数も含めて全額が配られる", async () => {
    const { pool, evaluator, solvers } = await withSubs(10);
    await time.increase(3601);
    const w = [solvers[0].address, solvers[1].address, solvers[2].address];
    const wt = [1n, 1n, 1n];
    await pool.finalize(0, w, wt, await sign(pool, evaluator, 0, w, wt));
    let sum = 0n;
    for (const a of w) sum += await pool.claimable(0, a);
    expect(sum).to.equal(R);
  });

  it("締切前は確定できない", async () => {
    const { pool, evaluator, solvers } = await withSubs(1);
    const w = [solvers[0].address], wt = [1n];
    await expect(pool.finalize(0, w, wt, await sign(pool, evaluator, 0, w, wt))).to.be.revertedWithCustomError(pool, "TooEarly");
  });

  it("評価者以外の署名は拒否", async () => {
    const { pool, solvers, creator } = await withSubs(1);
    await time.increase(3601);
    const w = [solvers[0].address], wt = [1n];
    await expect(pool.finalize(0, w, wt, await sign(pool, creator, 0, w, wt))).to.be.revertedWithCustomError(pool, "BadSignature");
  });

  it("署名後に当選者や重みを書き換えると拒否", async () => {
    const { pool, evaluator, solvers } = await withSubs(10);
    await time.increase(3601);
    const w = [solvers[0].address], wt = [1n];
    const sig = await sign(pool, evaluator, 0, w, wt);
    await expect(pool.finalize(0, [solvers[1].address], wt, sig)).to.be.revertedWithCustomError(pool, "BadSignature");
    await expect(pool.finalize(0, w, [2n], sig)).to.be.revertedWithCustomError(pool, "BadSignature");
  });

  it("枠超過・提出者以外・重複・重み0は拒否", async () => {
    const { pool, evaluator, solvers } = await withSubs(3); // 枠は1人
    await time.increase(3601);
    let w = [solvers[0].address, solvers[1].address], wt = [1n, 1n];
    await expect(pool.finalize(0, w, wt, await sign(pool, evaluator, 0, w, wt))).to.be.revertedWithCustomError(pool, "NotWinnerSet");
    w = [solvers[9].address]; wt = [1n];
    await expect(pool.finalize(0, w, wt, await sign(pool, evaluator, 0, w, wt))).to.be.revertedWithCustomError(pool, "NotWinnerSet");
    w = [solvers[0].address]; wt = [0n];
    await expect(pool.finalize(0, w, wt, await sign(pool, evaluator, 0, w, wt))).to.be.revertedWithCustomError(pool, "NotWinnerSet");
  });

  it("重複した当選者は拒否", async () => {
    const { pool, evaluator, solvers } = await withSubs(10);
    await time.increase(3601);
    const w = [solvers[0].address, solvers[0].address], wt = [1n, 1n];
    await expect(pool.finalize(0, w, wt, await sign(pool, evaluator, 0, w, wt))).to.be.revertedWithCustomError(pool, "NotWinnerSet");
  });

  it("二重確定は拒否", async () => {
    const { pool, evaluator, solvers } = await withSubs(1);
    await time.increase(3601);
    const w = [solvers[0].address], wt = [1n];
    const sig = await sign(pool, evaluator, 0, w, wt);
    await pool.finalize(0, w, wt, sig);
    await expect(pool.finalize(0, w, wt, sig)).to.be.revertedWithCustomError(pool, "NotOpen");
  });

  it("別タスクの署名は流用できない", async () => {
    const { pool, evaluator, solvers, deadline } = await withSubs(1);
    await pool.createTask("t2", R, deadline);
    await pool.connect(solvers[0]).submit(1, H("z"));
    await time.increase(3601);
    const w = [solvers[0].address], wt = [1n];
    const sig0 = await sign(pool, evaluator, 0, w, wt);
    await expect(pool.finalize(1, w, wt, sig0)).to.be.revertedWithCustomError(pool, "BadSignature");
  });

  it("提出ゼロなら締切後に出題者が返金できる", async () => {
    const { pool, token, creator, deadline } = await loadFixture(setup);
    await pool.createTask("t", R, deadline);
    await expect(pool.refund(0)).to.be.revertedWithCustomError(pool, "TooEarly");
    await time.increase(3601);
    await pool.refund(0);
    expect(await token.balanceOf(creator)).to.equal(R * 10n);
    await expect(pool.refund(0)).to.be.revertedWithCustomError(pool, "NotOpen");
  });

  it("提出があれば、評価タイムアウトまで返金できない/後は返金可", async () => {
    const { pool, solvers } = await withSubs(1);
    await time.increase(3601);
    await expect(pool.refund(0)).to.be.revertedWithCustomError(pool, "TooEarly");
    await time.increase(7 * 86400);
    await pool.refund(0);
    // 返金後は確定できない
    await expect(pool.connect(solvers[0]).claim(0)).to.be.revertedWithCustomError(pool, "NothingToClaim");
  });

  it("出題者以外は返金できない", async () => {
    const { pool, solvers, deadline } = await loadFixture(setup);
    await pool.createTask("t", R, deadline);
    await time.increase(3601);
    await expect(pool.connect(solvers[0]).refund(0)).to.be.revertedWithCustomError(pool, "NotCreator");
  });
});
