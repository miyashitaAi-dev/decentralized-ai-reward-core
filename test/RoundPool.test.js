const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time, loadFixture } = require("@nomicfoundation/hardhat-toolbox/network-helpers");

const E = (n) => ethers.parseEther(String(n));
const H = (s) => ethers.id(s);
const REWARD = E(1000), STAKE = E(10);

async function setup() {
  const [creator, v1, v2, v3, outsider, ...s] = await ethers.getSigners();
  const vals = [v1, v2, v3];
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, vals.map((v) => v.address), 2, 0, 0, 0);
  await token.mint(creator.address, REWARD * 10n);
  await token.connect(creator).approve(pool, REWARD * 10n);
  for (const x of s.slice(0, 8)) {
    await token.mint(x.address, E(100));
    await token.connect(x).approve(pool, E(100));
  }
  return { creator, vals, outsider, solvers: s.slice(0, 8), token, pool };
}

// 署名はアドレスの昇順に並べる(コントラクトが重複を弾くため)
async function sigs(signers, digest) {
  const sorted = [...signers].sort((a, b) => (BigInt(a.address) < BigInt(b.address) ? -1 : 1));
  return Promise.all(sorted.map((x) => x.signMessage(ethers.getBytes(digest))));
}

async function open(c, nSolvers = 4) {
  const deadline = (await time.latest()) + 3600;
  await c.pool.createRound(H("base0"), H("eval0"), REWARD, STAKE, deadline);
  for (let i = 0; i < nSolvers; i++) await c.pool.connect(c.solvers[i]).submitBranch(0, H("d" + i), H("data" + i));
  return deadline;
}

async function finalize(c, winnerIdx, weights, signers = null, newBase = H("base1")) {
  await time.increase(3601);
  const w = winnerIdx.map((i) => c.solvers[i].address);
  const digest = await c.pool.finalizeDigest(0, newBase, w, weights);
  return { w, tx: c.pool.finalize(0, newBase, w, weights, await sigs(signers || c.vals.slice(0, 2), digest)) };
}

describe("RoundPool", () => {
  it("開始で報酬が預けられ、提出で預け金が預けられる", async () => {
    const c = await loadFixture(setup);
    await open(c, 2);
    expect(await c.token.balanceOf(c.pool)).to.equal(REWARD + STAKE * 2n);
    expect((await c.pool.getRound(0)).submissions).to.equal(2);
  });

  it("不正な開始・提出は拒否", async () => {
    const c = await loadFixture(setup);
    const dl = (await time.latest()) + 3600;
    await expect(c.pool.createRound(ethers.ZeroHash, H("e"), REWARD, STAKE, dl)).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await expect(c.pool.createRound(H("b"), H("e"), REWARD, 0, dl)).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await open(c, 1);
    await expect(c.pool.connect(c.solvers[0]).submitBranch(0, H("x"), H("y"))).to.be.revertedWithCustomError(c.pool, "AlreadySubmitted");
    await expect(c.pool.connect(c.solvers[1]).submitBranch(0, ethers.ZeroHash, H("y"))).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await time.increase(3601);
    await expect(c.pool.connect(c.solvers[1]).submitBranch(0, H("x"), H("y"))).to.be.revertedWithCustomError(c.pool, "TooLate");
  });

  it("委員会の署名(2/3)で確定でき、重み比例で報酬が決まる", async () => {
    const c = await loadFixture(setup);
    await open(c);
    const { w, tx } = await finalize(c, [0, 2], [3n, 1n]);
    await expect(tx).to.emit(c.pool, "Finalized");
    expect(await c.pool.rewardOf(0, w[0])).to.equal((REWARD * 3n) / 4n);
    expect(await c.pool.rewardOf(0, w[1])).to.equal(REWARD / 4n);
    expect((await c.pool.getRound(0)).newBaseHash).to.equal(H("base1"));
  });

  it("署名が足りない・委員会外・重複・並びが違うものは拒否", async () => {
    const c = await loadFixture(setup);
    await open(c);
    await time.increase(3601);
    const w = [c.solvers[0].address], wt = [1n];
    const d = await c.pool.finalizeDigest(0, H("base1"), w, wt);
    await expect(c.pool.finalize(0, H("base1"), w, wt, await sigs([c.vals[0]], d))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await expect(c.pool.finalize(0, H("base1"), w, wt, await sigs([c.vals[0], c.outsider], d))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    const one = await c.vals[0].signMessage(ethers.getBytes(d));
    await expect(c.pool.finalize(0, H("base1"), w, wt, [one, one])).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    const two = await sigs(c.vals.slice(0, 2), d);
    await expect(c.pool.finalize(0, H("base1"), w, wt, [...two].reverse())).to.be.revertedWithCustomError(c.pool, "BadSignatures");
  });

  it("署名後に当選者・重み・次の基準モデルを書き換えると拒否", async () => {
    const c = await loadFixture(setup);
    await open(c);
    await time.increase(3601);
    const w = [c.solvers[0].address], wt = [1n];
    const sg = await sigs(c.vals.slice(0, 2), await c.pool.finalizeDigest(0, H("base1"), w, wt));
    await expect(c.pool.finalize(0, H("evil"), w, wt, sg)).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await expect(c.pool.finalize(0, H("base1"), [c.solvers[1].address], wt, sg)).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await expect(c.pool.finalize(0, H("base1"), w, [2n], sg)).to.be.revertedWithCustomError(c.pool, "BadSignatures");
  });

  it("締切前・提出者以外・重複・重み0・二重確定は拒否", async () => {
    const c = await loadFixture(setup);
    await open(c);
    const w0 = [c.solvers[0].address];
    let sg = await sigs(c.vals.slice(0, 2), await c.pool.finalizeDigest(0, H("b"), w0, [1n]));
    await expect(c.pool.finalize(0, H("b"), w0, [1n], sg)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(3601);
    const bad = [
      [[c.solvers[7].address], [1n]],                          // 提出者でない
      [[c.solvers[0].address, c.solvers[0].address], [1n, 1n]], // 重複
      [[c.solvers[0].address], [0n]],                          // 重み0
    ];
    for (const [w, wt] of bad) {
      sg = await sigs(c.vals.slice(0, 2), await c.pool.finalizeDigest(0, H("b"), w, wt));
      await expect(c.pool.finalize(0, H("b"), w, wt, sg)).to.be.revertedWithCustomError(c.pool, "NotWinnerSet");
    }
    sg = await sigs(c.vals.slice(0, 2), await c.pool.finalizeDigest(0, H("b"), w0, [1n]));
    await c.pool.finalize(0, H("b"), w0, [1n], sg);
    await expect(c.pool.finalize(0, H("b"), w0, [1n], sg)).to.be.revertedWithCustomError(c.pool, "NotOpen");
  });

  it("異議期間が過ぎるまで受け取れず、その後は採用枝=報酬+預け金、他=預け金", async () => {
    const c = await loadFixture(setup);
    await open(c);
    const { w, tx } = await finalize(c, [0], [1n]);
    await tx;
    await expect(c.pool.connect(c.solvers[0]).claim(0)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(3 * 86400 + 1);
    await c.pool.connect(c.solvers[0]).claim(0);
    await c.pool.connect(c.solvers[1]).claim(0);
    expect(await c.token.balanceOf(w[0])).to.equal(E(100) + REWARD);
    expect(await c.token.balanceOf(c.solvers[1].address)).to.equal(E(100));
    await expect(c.pool.connect(c.solvers[1]).claim(0)).to.be.revertedWithCustomError(c.pool, "NothingToClaim");
    await expect(c.pool.connect(c.solvers[7]).claim(0)).to.be.revertedWithCustomError(c.pool, "NothingToClaim");
    // 全員が受け取った後、残高に取り残しがない(2人が未請求の預け金だけ)
    expect(await c.token.balanceOf(c.pool)).to.equal(STAKE * 2n);
  });

  it("毒入りと認定された枝は、報酬と預け金が没収され、報告者と出題者で半分ずつ", async () => {
    const c = await loadFixture(setup);
    await open(c);
    const { w, tx } = await finalize(c, [0], [1n]);
    await tx;
    const reporter = c.outsider.address;
    const ev = H("poison-evidence");
    const sg = await sigs(c.vals.slice(1, 3), await c.pool.slashDigest(0, w[0], ev, reporter));
    const creatorBefore = await c.token.balanceOf(c.creator.address);
    await expect(c.pool.slash(0, w[0], ev, reporter, sg)).to.emit(c.pool, "Slashed");
    const total = REWARD + STAKE;
    expect(await c.token.balanceOf(reporter)).to.equal(total / 2n);
    expect((await c.token.balanceOf(c.creator.address)) - creatorBefore).to.equal(total - total / 2n);
    await time.increase(3 * 86400 + 1);
    await expect(c.pool.connect(c.solvers[0]).claim(0)).to.be.revertedWithCustomError(c.pool, "NothingToClaim");
    await expect(c.pool.slash(0, w[0], ev, reporter, sg)).to.be.revertedWithCustomError(c.pool, "WindowClosed");
  });

  it("没収の署名は報告者を縛る(横取り不可)・署名不足・二重没収は拒否", async () => {
    const c = await loadFixture(setup);
    await open(c);
    const { w, tx } = await finalize(c, [0], [1n]);
    await tx;
    const ev = H("e");
    const sg = await sigs(c.vals.slice(0, 2), await c.pool.slashDigest(0, w[0], ev, c.outsider.address));
    await expect(c.pool.slash(0, w[0], ev, c.solvers[5].address, sg)).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    const one = await sigs([c.vals[0]], await c.pool.slashDigest(0, w[0], ev, c.outsider.address));
    await expect(c.pool.slash(0, w[0], ev, c.outsider.address, one)).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await c.pool.slash(0, w[0], ev, c.outsider.address, sg);
    await expect(c.pool.slash(0, w[0], ev, c.outsider.address, sg)).to.be.revertedWithCustomError(c.pool, "BadArgs");
  });

  it("締切前は没収できない。締切後・確定前なら、預け金だけ没収でき、その枝は当選者にできない", async () => {
    const c = await loadFixture(setup);
    await open(c);
    const s0 = c.solvers[0].address, ev = H("e");
    let sg = await sigs(c.vals.slice(0, 2), await c.pool.slashDigest(0, s0, ev, c.outsider.address));
    await expect(c.pool.slash(0, s0, ev, c.outsider.address, sg)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(3601);
    await c.pool.slash(0, s0, ev, c.outsider.address, sg); // 確定前: 預け金のみ
    expect(await c.token.balanceOf(c.outsider.address)).to.equal(STAKE / 2n);
    const wt = [1n];
    sg = await sigs(c.vals.slice(0, 2), await c.pool.finalizeDigest(0, H("b1"), [s0], wt));
    await expect(c.pool.finalize(0, H("b1"), [s0], wt, sg)).to.be.revertedWithCustomError(c.pool, "NotWinnerSet");
  });

  it("返金されたラウンドは没収できない", async () => {
    const c = await loadFixture(setup);
    await open(c, 0);
    await time.increase(3601);
    await c.pool.refund(0);
    const sg = await sigs(c.vals.slice(0, 2), await c.pool.slashDigest(0, c.solvers[0].address, H("e"), c.outsider.address));
    await expect(c.pool.slash(0, c.solvers[0].address, H("e"), c.outsider.address, sg)).to.be.revertedWithCustomError(c.pool, "NotFinalized");
  });

  it("提出ゼロなら締切後に出題者が返金できる", async () => {
    const c = await loadFixture(setup);
    await open(c, 0);
    await expect(c.pool.refund(0)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(3601);
    await c.pool.refund(0);
    expect(await c.token.balanceOf(c.creator.address)).to.equal(REWARD * 10n);
    await expect(c.pool.refund(0)).to.be.revertedWithCustomError(c.pool, "NotOpen");
  });

  it("未確定のまま期限切れなら、出題者は報酬を、提出者は預け金を取り戻せる", async () => {
    const c = await loadFixture(setup);
    await open(c, 2);
    await time.increase(3601);
    await expect(c.pool.refund(0)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(7 * 86400);
    await expect(c.pool.connect(c.solvers[0]).refund(0)).to.be.revertedWithCustomError(c.pool, "NotCreator");
    await c.pool.refund(0);
    await c.pool.connect(c.solvers[0]).claim(0);
    expect(await c.token.balanceOf(c.solvers[0].address)).to.equal(E(100));
    expect(await c.token.balanceOf(c.creator.address)).to.equal(REWARD * 10n);
  });

  it("委員会の設定が不正なら配備できない", async () => {
    const c = await loadFixture(setup);
    const F = await ethers.getContractFactory("RoundPool");
    const a = c.vals.map((v) => v.address);
    await expect(F.deploy(c.token, a, 0, 0, 0, 0)).to.be.revertedWithCustomError(F, "BadArgs");
    await expect(F.deploy(c.token, a, 4, 0, 0, 0)).to.be.revertedWithCustomError(F, "BadArgs");
    await expect(F.deploy(c.token, [a[0], a[0]], 1, 0, 0, 0)).to.be.revertedWithCustomError(F, "BadArgs");
  });
});
