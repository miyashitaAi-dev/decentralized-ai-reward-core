// 誰でも出せる異議(異議用の預け金つき)のテスト。
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time, loadFixture } = require("@nomicfoundation/hardhat-toolbox/network-helpers");

const E = (n) => ethers.parseEther(String(n));
const H = (s) => ethers.id(s);
const REWARD = E(1000), STAKE = E(10), BOND = E(5), WINDOW = 3 * 24 * 3600, TIMEOUT = 2 * 24 * 3600;

async function setup() {
  const [creator, v1, v2, v3, challenger, other, ...s] = await ethers.getSigners();
  const vals = [v1, v2, v3];
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, vals.map((v) => v.address), 2, 0, 0, 0);
  await token.mint(creator.address, REWARD * 10n);
  await token.connect(creator).approve(pool, REWARD * 10n);
  for (const x of [challenger, other, ...s.slice(0, 4)]) { await token.mint(x.address, E(100)); await token.connect(x).approve(pool, E(100)); }
  const dl = (await time.latest()) + 3600;
  await pool.createRound(H("b0"), H("e0"), REWARD, STAKE, dl);
  const solvers = s.slice(0, 3);
  for (let i = 0; i < 3; i++) await pool.connect(solvers[i]).submitBranch(0, H("d" + i), H("x" + i));
  await time.increase(3601);
  const w = [solvers[0].address, solvers[1].address], wt = [1n, 1n];
  const d = await pool.finalizeDigest(0, H("b1"), w, wt);
  await pool.finalize(0, H("b1"), w, wt, await sigs(vals.slice(0, 2), d));
  return { creator, vals, challenger, other, solvers, token, pool };
}
async function sigs(signers, digest) {
  const sorted = [...signers].sort((a, b) => (BigInt(a.address) < BigInt(b.address) ? -1 : 1));
  return Promise.all(sorted.map((x) => x.signMessage(ethers.getBytes(digest))));
}
const EV = H("evidence");

describe("RoundPool: 誰でも出せる異議", () => {
  it("異議期間内なら誰でも預け金を添えて出せる。範囲外・期間後は拒否", async () => {
    const c = await loadFixture(setup);
    await expect(c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV)).to.emit(c.pool, "ChallengeOpened");
    expect(await c.token.balanceOf(c.pool)).to.be.gte(BOND);
    await expect(c.pool.connect(c.challenger).openChallenge(0, c.other.address, EV)).to.be.revertedWithCustomError(c.pool, "BadArgs"); // 提出していない人
    await expect(c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, ethers.ZeroHash)).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await time.increase(WINDOW + 1);
    await expect(c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV)).to.be.revertedWithCustomError(c.pool, "WindowClosed");
  });

  it("委員会が妥当と署名すると没収が実行され、異議者に預け金が返り、報酬の半分も受け取る", async () => {
    const c = await loadFixture(setup);
    await c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV);
    const before = await c.token.balanceOf(c.challenger.address);
    const d = await c.pool.resolveDigest(0, true);
    await expect(c.pool.resolveChallenge(0, true, await sigs(c.vals.slice(0, 2), d))).to.emit(c.pool, "Slashed");
    const amount = STAKE + REWARD / 2n;
    expect(await c.token.balanceOf(c.challenger.address)).to.equal(before + BOND + amount / 2n);
    expect((await c.pool.branchOf(0, c.solvers[0].address)).slashed).to.equal(true);
    await time.increase(WINDOW + 1);
    await expect(c.pool.connect(c.solvers[0]).claim(0)).to.be.revertedWithCustomError(c.pool, "NothingToClaim");
  });

  it("却下されると預け金は出題者へ。提出者は受け取れる", async () => {
    const c = await loadFixture(setup);
    await c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV);
    const cr = await c.token.balanceOf(c.creator.address);
    const d = await c.pool.resolveDigest(0, false);
    await c.pool.resolveChallenge(0, false, await sigs(c.vals.slice(0, 2), d));
    expect(await c.token.balanceOf(c.creator.address)).to.equal(cr + BOND);
    await time.increase(WINDOW + 1);
    await c.pool.connect(c.solvers[0]).claim(0);
  });

  it("未決の間は、その枝の提出者は受け取れない(他の人は受け取れる)", async () => {
    const c = await loadFixture(setup);
    await c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV);
    await time.increase(WINDOW + 1);
    await expect(c.pool.connect(c.solvers[0]).claim(0)).to.be.revertedWithCustomError(c.pool, "ChallengePending");
    await c.pool.connect(c.solvers[1]).claim(0);
  });

  it("委員会が応答しないとき、応答期限の後に異議者は預け金を取り戻せ、提出者も受け取れる", async () => {
    const c = await loadFixture(setup);
    await c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV);
    await expect(c.pool.connect(c.challenger).reclaimChallengeBond(0)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(WINDOW + 1);
    const before = await c.token.balanceOf(c.challenger.address);
    await c.pool.connect(c.challenger).reclaimChallengeBond(0);
    expect(await c.token.balanceOf(c.challenger.address)).to.equal(before + BOND);
    await expect(c.pool.reclaimChallengeBond(0)).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await c.pool.connect(c.solvers[0]).claim(0);
  });

  it("署名不足・二重の解決・異議期間後の解決(開いた時点が期間内なら可)", async () => {
    const c = await loadFixture(setup);
    await c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV);
    const d = await c.pool.resolveDigest(0, true);
    await expect(c.pool.resolveChallenge(0, true, await sigs([c.vals[0]], d))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    // 「却下」の署名で「妥当」を通すことはできない
    const dNo = await c.pool.resolveDigest(0, false);
    await expect(c.pool.resolveChallenge(0, true, await sigs(c.vals.slice(0, 2), dNo))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await time.increase(WINDOW + 100); // 期間をまたいでも、期間内に開いた異議は解決できる
    await c.pool.resolveChallenge(0, true, await sigs(c.vals.slice(0, 2), d));
    await expect(c.pool.resolveChallenge(0, true, await sigs(c.vals.slice(0, 2), d))).to.be.revertedWithCustomError(c.pool, "BadArgs");
  });

  it("異議を悪用した嫌がらせには預け金がかかる(却下されると失う)", async () => {
    const c = await loadFixture(setup);
    const before = await c.token.balanceOf(c.challenger.address);
    await c.pool.connect(c.challenger).openChallenge(0, c.solvers[0].address, EV);
    const d = await c.pool.resolveDigest(0, false);
    await c.pool.resolveChallenge(0, false, await sigs(c.vals.slice(0, 2), d));
    expect(await c.token.balanceOf(c.challenger.address)).to.equal(before - BOND);
  });
});
