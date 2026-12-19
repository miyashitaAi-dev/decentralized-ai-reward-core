// 検証役の預け金・抜き打ち検査(RoundPool の追加機能)のテスト。
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time, loadFixture } = require("@nomicfoundation/hardhat-toolbox/network-helpers");

const E = (n) => ethers.parseEther(String(n));
const H = (s) => ethers.id(s);
const REWARD = E(1000), STAKE = E(10), VSTAKE = E(500), WINDOW = 3 * 24 * 3600;

async function setup() {
  const [creator, v1, v2, v3, outsider, reporter, ...s] = await ethers.getSigners();
  const vals = [v1, v2, v3];
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, vals.map((v) => v.address), 2, VSTAKE, 2, 0);
  await token.mint(creator.address, REWARD * 10n);
  await token.connect(creator).approve(pool, REWARD * 10n);
  for (const x of s.slice(0, 6)) { await token.mint(x.address, E(100)); await token.connect(x).approve(pool, E(100)); }
  for (const v of vals) { await token.mint(v.address, VSTAKE); await token.connect(v).approve(pool, VSTAKE); }
  return { creator, vals, outsider, reporter, solvers: s.slice(0, 6), token, pool };
}
async function sigs(signers, digest) {
  const sorted = [...signers].sort((a, b) => (BigInt(a.address) < BigInt(b.address) ? -1 : 1));
  return Promise.all(sorted.map((x) => x.signMessage(ethers.getBytes(digest))));
}
async function openRound(c, n = 5) {
  const dl = (await time.latest()) + 3600;
  await c.pool.createRound(H("base0"), H("eval0"), REWARD, STAKE, dl);
  for (let i = 0; i < n; i++) await c.pool.connect(c.solvers[i]).submitBranch(0, H("d" + i), H("x" + i));
  await time.increase(3601);
}
async function stakeAll(c, who = c.vals) { for (const v of who) await c.pool.connect(v).stakeAsValidator(); }
async function finalizeWith(c, winnerIdx, signers) {
  const w = winnerIdx.map((i) => c.solvers[i].address), wt = winnerIdx.map(() => 1n);
  const d = await c.pool.finalizeDigest(0, H("base1"), w, wt);
  return c.pool.finalize(0, H("base1"), w, wt, await sigs(signers, d));
}

describe("RoundPool: 検証役の預け金と抜き打ち検査", () => {
  it("預け金を入れていない検証役の署名は受け付けない", async () => {
    const c = await loadFixture(setup);
    await openRound(c);
    await c.pool.drawAudit(0);
    await stakeAll(c, [c.vals[0]]); // 1人だけ
    await expect(finalizeWith(c, [0], [c.vals[0], c.vals[1]])).to.be.revertedWithCustomError(c.pool, "NotStaked");
    await stakeAll(c, [c.vals[1]]);
    await expect(finalizeWith(c, [0], [c.vals[0], c.vals[1]])).to.emit(c.pool, "Finalized");
  });

  it("検証役以外は預け金を入れられない・二重に入れられない", async () => {
    const c = await loadFixture(setup);
    await expect(c.pool.connect(c.outsider).stakeAsValidator()).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await c.pool.connect(c.vals[0]).stakeAsValidator();
    await expect(c.pool.connect(c.vals[0]).stakeAsValidator()).to.be.revertedWithCustomError(c.pool, "BadArgs");
  });

  it("確定には、抜き打ちの乱数の種が決まっていることが必要で、種は署名の対象に含まれる", async () => {
    const c = await loadFixture(setup);
    await openRound(c);
    await stakeAll(c);
    await expect(finalizeWith(c, [0], c.vals.slice(0, 2))).to.be.revertedWithCustomError(c.pool, "AuditNotDrawn");
    const before = await c.pool.finalizeDigest(0, H("base1"), [c.solvers[0].address], [1n]);
    await c.pool.drawAudit(0);
    const after = await c.pool.finalizeDigest(0, H("base1"), [c.solvers[0].address], [1n]);
    expect(after).to.not.equal(before);
    await expect(c.pool.drawAudit(0)).to.be.revertedWithCustomError(c.pool, "AlreadyDrawn");
  });

  it("締切前は種を決められない。対象は提出者の中から重複なく決まる", async () => {
    const c = await loadFixture(setup);
    const dl = (await time.latest()) + 3600;
    await c.pool.createRound(H("b"), H("e"), REWARD, STAKE, dl);
    for (let i = 0; i < 5; i++) await c.pool.connect(c.solvers[i]).submitBranch(0, H("d" + i), H("x" + i));
    await expect(c.pool.drawAudit(0)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(3601);
    await c.pool.drawAudit(0);
    const t = await c.pool.auditTargets(0);
    expect(t.length).to.equal(2);
    expect(t[0]).to.not.equal(t[1]);
    const all = (await c.pool.solversOf(0));
    for (const a of t) expect(all).to.include(a);
  });

  it("提出が検査数より少なくても動く", async () => {
    const c = await loadFixture(setup);
    await openRound(c, 1);
    await c.pool.drawAudit(0);
    expect((await c.pool.auditTargets(0)).length).to.equal(1);
  });

  it("確定後に採用枝の不正が見つかると、署名した検証役が預け金の半分を失い、報告者が受け取る", async () => {
    const c = await loadFixture(setup);
    await openRound(c);
    await c.pool.drawAudit(0);
    await stakeAll(c);
    await finalizeWith(c, [0], [c.vals[0], c.vals[1]]); // vals[2] は署名しない
    const bad = c.solvers[0].address, ev = H("poison");
    const d = await c.pool.slashDigest(0, bad, ev, c.reporter.address);
    const before = await c.token.balanceOf(c.reporter.address);
    await expect(c.pool.slash(0, bad, ev, c.reporter.address, await sigs([c.vals[1], c.vals[2]], d)))
      .to.emit(c.pool, "SignerPenalized");
    expect(await c.pool.staked(c.vals[0].address)).to.equal(VSTAKE / 2n);
    expect(await c.pool.staked(c.vals[1].address)).to.equal(VSTAKE / 2n);
    expect(await c.pool.staked(c.vals[2].address)).to.equal(VSTAKE); // 署名していない人は無傷
    // 報告者 = (預け金+報酬)の半分 + 検証役の罰金2人分
    const expected = (STAKE + REWARD) / 2n + VSTAKE;
    expect(await c.token.balanceOf(c.reporter.address)).to.equal(before + expected);
  });

  it("確定前に見つかった不正(提出者の預け金のみ)では、検証役は罰されない", async () => {
    const c = await loadFixture(setup);
    await openRound(c);
    await stakeAll(c);
    const bad = c.solvers[1].address, ev = H("poison");
    const d = await c.pool.slashDigest(0, bad, ev, c.reporter.address);
    await c.pool.slash(0, bad, ev, c.reporter.address, await sigs(c.vals.slice(0, 2), d));
    for (const v of c.vals) expect(await c.pool.staked(v.address)).to.equal(VSTAKE);
  });

  it("署名した確定の異議期間が終わるまで、預け金は引き出せない。終わると引き出せる", async () => {
    const c = await loadFixture(setup);
    await openRound(c);
    await c.pool.drawAudit(0);
    await stakeAll(c);
    await finalizeWith(c, [0], [c.vals[0], c.vals[1]]);
    await expect(c.pool.connect(c.vals[0]).withdrawValidatorStake()).to.be.revertedWithCustomError(c.pool, "StillLocked");
    await c.pool.connect(c.vals[2]).withdrawValidatorStake(); // 署名しなかった人はすぐ引き出せる
    await time.increase(WINDOW + 1);
    await expect(c.pool.connect(c.vals[0]).withdrawValidatorStake()).to.emit(c.pool, "ValidatorWithdrew");
    expect(await c.token.balanceOf(c.vals[0].address)).to.equal(VSTAKE);
  });

  it("引き出した後は署名しても数えられない(預け金が必要)", async () => {
    const c = await loadFixture(setup);
    await openRound(c);
    await c.pool.drawAudit(0);
    await stakeAll(c);
    await c.pool.connect(c.vals[0]).withdrawValidatorStake();
    await expect(finalizeWith(c, [0], [c.vals[0], c.vals[1]])).to.be.revertedWithCustomError(c.pool, "NotStaked");
  });
});
