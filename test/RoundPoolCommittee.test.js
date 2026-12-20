// 案B: 登録制の検証役プールと、ラウンドごとの抽選委員会のテスト。
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time, loadFixture } = require("@nomicfoundation/hardhat-toolbox/network-helpers");

const E = (n) => ethers.parseEther(String(n));
const H = (s) => ethers.id(s);
const REWARD = E(1000), STAKE = E(10), VSTAKE = E(500), WINDOW = 3 * 24 * 3600;

async function setup() {
  const [creator, reporter, ...rest] = await ethers.getSigners();
  const regs = rest.slice(0, 8);        // 登録する検証役の候補
  const solvers = rest.slice(8, 14);
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, [], 0, VSTAKE, 2, 4); // 委員会4人 → 閾値3
  await token.mint(creator.address, REWARD * 10n);
  await token.connect(creator).approve(pool, REWARD * 10n);
  for (const x of solvers) { await token.mint(x.address, E(100)); await token.connect(x).approve(pool, E(100)); }
  for (const v of regs) { await token.mint(v.address, VSTAKE * 2n); await token.connect(v).approve(pool, VSTAKE * 2n); }
  return { creator, reporter, regs, solvers, token, pool };
}
const byAddr = (c, a) => c.regs.find((v) => v.address === a);
async function sigs(signers, digest) {
  const sorted = [...signers].sort((a, b) => (BigInt(a.address) < BigInt(b.address) ? -1 : 1));
  return Promise.all(sorted.map((x) => x.signMessage(ethers.getBytes(digest))));
}
async function registerAll(c, who = c.regs) { for (const v of who) await c.pool.connect(v).registerValidator(); }
async function openRound(c, n = 5) {
  const dl = (await time.latest()) + 3600;
  await c.pool.createRound(H("base0"), H("eval0"), REWARD, STAKE, dl);
  for (let i = 0; i < n; i++) await c.pool.connect(c.solvers[i]).submitBranch(0, H("d" + i), H("x" + i));
  await time.increase(3601);
}
async function finalizeWith(c, winnerIdx, signers) {
  const w = winnerIdx.map((i) => c.solvers[i].address), wt = winnerIdx.map(() => 1n);
  const d = await c.pool.finalizeDigest(0, H("base1"), w, wt);
  return c.pool.finalize(0, H("base1"), w, wt, await sigs(signers, d));
}
async function drawn(c) {
  await registerAll(c);
  await openRound(c);
  await c.pool.drawAudit(0);
  const m = (await c.pool.committeeOf(0)).map((a) => byAddr(c, a));
  return m;
}

describe("RoundPool 案B: 登録制と抽選委員会", () => {
  it("設定: 委員会は3人以上・預け金必須・固定の検証役は持たない", async () => {
    const c = await loadFixture(setup);
    const F = await ethers.getContractFactory("RoundPool");
    await expect(F.deploy(c.token, [], 0, VSTAKE, 2, 2)).to.be.revertedWithCustomError(F, "BadArgs");
    await expect(F.deploy(c.token, [], 0, 0, 2, 4)).to.be.revertedWithCustomError(F, "BadArgs");
    await expect(F.deploy(c.token, [c.regs[0].address], 1, VSTAKE, 2, 4)).to.be.revertedWithCustomError(F, "BadArgs");
  });

  it("登録: 預け金が入り、二重登録はできない。固定方式の stakeAsValidator は使えない", async () => {
    const c = await loadFixture(setup);
    await c.pool.connect(c.regs[0]).registerValidator();
    expect(await c.pool.staked(c.regs[0].address)).to.equal(VSTAKE);
    expect(await c.pool.registry()).to.deep.equal([c.regs[0].address]);
    await expect(c.pool.connect(c.regs[0]).registerValidator()).to.be.revertedWithCustomError(c.pool, "BadArgs");
    await expect(c.pool.connect(c.regs[0]).stakeAsValidator()).to.be.revertedWithCustomError(c.pool, "BadArgs");
  });

  it("候補が委員会の人数に満たなければ、抽選できない", async () => {
    const c = await loadFixture(setup);
    await registerAll(c, c.regs.slice(0, 3));
    await openRound(c);
    await expect(c.pool.drawAudit(0)).to.be.revertedWithCustomError(c.pool, "NotEnoughValidators");
  });

  it("抽選: 委員会は4人・重複なし・登録者の中から。閾値は3(2/3切り上げ)", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    expect(m.length).to.equal(4);
    expect(new Set(m.map((x) => x.address)).size).to.equal(4);
    expect(await c.pool.roundThreshold(0)).to.equal(3n);
  });

  it("委員会の署名なら確定できる。閾値(3人)に足りなければ失敗", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    await expect(finalizeWith(c, [0], m.slice(0, 2))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await expect(finalizeWith(c, [0], m.slice(0, 3))).to.emit(c.pool, "Finalized");
    expect((await c.pool.signersOf(0)).length).to.equal(3);
  });

  it("委員会に入っていない登録者の署名は受け付けない", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    const out = c.regs.find((v) => !m.includes(v));
    await expect(finalizeWith(c, [0], [m[0], m[1], out])).to.be.revertedWithCustomError(c.pool, "BadSignatures");
  });

  it("抽選前は確定できない", async () => {
    const c = await loadFixture(setup);
    await registerAll(c);
    await openRound(c);
    await expect(finalizeWith(c, [0], c.regs.slice(0, 3))).to.be.revertedWithCustomError(c.pool, "AuditNotDrawn");
  });

  it("締切後に登録した者は、そのラウンドの抽選に入らない", async () => {
    const c = await loadFixture(setup);
    await registerAll(c, c.regs.slice(0, 4));
    await openRound(c);
    await registerAll(c, c.regs.slice(4)); // 締切の後に駆け込み登録
    await c.pool.drawAudit(0);
    const m = await c.pool.committeeOf(0);
    const late = c.regs.slice(4).map((v) => v.address);
    for (const a of m) expect(late).to.not.include(a);
  });

  it("抽選された検証役は、異議期間が終わるまで預け金を引き出せない", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    await expect(c.pool.connect(m[0]).withdrawValidatorStake()).to.be.revertedWithCustomError(c.pool, "StillLocked");
    const other = c.regs.find((v) => !m.includes(v));
    await c.pool.connect(other).withdrawValidatorStake();           // 抽選されなかった者は出られる
    expect(await c.pool.registeredAt(other.address)).to.equal(0n);  // 登録簿からも消える
    expect(await c.pool.registry()).to.not.include(other.address);
  });

  it("確定後に不正な枝が見つかると、署名した委員が50%を失い、登録から外れる", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    const signers = m.slice(0, 3);
    await finalizeWith(c, [0, 1], signers);
    const bad = c.solvers[0].address, ev = H("poison");
    const d = await c.pool.slashDigest(0, bad, ev, c.reporter.address);
    await c.pool.slash(0, bad, ev, c.reporter.address, await sigs(m.slice(1, 4), d)); // 署名者は委員会の3人
    for (const s of signers) {
      expect(await c.pool.staked(s.address)).to.equal(VSTAKE / 2n);
      expect(await c.pool.registeredAt(s.address)).to.equal(0n);
    }
    expect(await c.pool.staked(m[3].address)).to.equal(VSTAKE);      // 署名しなかった委員は無傷
    expect(await c.pool.registry()).to.include(m[3].address);
  });

  it("罰則で外れた検証役は、不足分を足すと戻れる", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    await finalizeWith(c, [0, 1], m.slice(0, 3));
    const bad = c.solvers[0].address, ev = H("poison");
    const d = await c.pool.slashDigest(0, bad, ev, c.reporter.address);
    await c.pool.slash(0, bad, ev, c.reporter.address, await sigs(m.slice(1, 4), d));
    await c.pool.connect(m[0]).registerValidator();
    expect(await c.pool.staked(m[0].address)).to.equal(VSTAKE);
    expect(await c.pool.registry()).to.include(m[0].address);
  });

  it("異議の判定も、そのラウンドの委員会の署名が必要", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    await finalizeWith(c, [0, 1], m.slice(0, 3));
    await c.token.mint(c.reporter.address, E(10));
    await c.token.connect(c.reporter).approve(c.pool, E(10));
    await c.pool.connect(c.reporter).openChallenge(0, c.solvers[0].address, H("ev"));
    const out = c.regs.find((v) => !m.includes(v));
    const d = await c.pool.resolveDigest(0, true);
    await expect(c.pool.resolveChallenge(0, true, await sigs([m[0], m[1], out], d))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    await expect(c.pool.resolveChallenge(0, true, await sigs(m.slice(0, 3), d))).to.emit(c.pool, "ChallengeResolved");
    expect((await c.pool.getChallenge(0)).resolved).to.equal(true);
  });

  it("ラウンドごとに委員会が変わりうる(別のラウンドは別の乱数の種)", async () => {
    const c = await loadFixture(setup);
    await registerAll(c);
    const seen = new Set();
    for (let r = 0; r < 4; r++) {
      const dl = (await time.latest()) + 3600;
      await c.pool.createRound(H("b" + r), H("e" + r), REWARD, STAKE, dl);
      await c.pool.connect(c.solvers[0]).submitBranch(r, H("d"), H("x"));
      await time.increase(3601);
      await c.pool.drawAudit(r);
      seen.add((await c.pool.committeeOf(r)).join());
    }
    expect(seen.size).to.be.greaterThan(1);
  });
});

describe("RoundPool 案B: 委員会が動かないとき", () => {
  const DAY = 24 * 3600;
  it("時間内は引き直せない。過ぎると、前の委員を除いて引き直せる", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    await expect(c.pool.redrawCommittee(0)).to.be.revertedWithCustomError(c.pool, "TooEarly");
    await time.increase(2 * DAY + 1);
    await expect(c.pool.redrawCommittee(0)).to.emit(c.pool, "CommitteeRedrawn");
    const m2 = await c.pool.committeeOf(0);
    expect(m2.length).to.equal(4);
    for (const a of m2) expect(m.map((x) => x.address)).to.not.include(a);
  });

  it("引き直した後は、新しい委員会の署名だけが有効(前の委員は無効)", async () => {
    const c = await loadFixture(setup);
    const m = await drawn(c);
    await time.increase(2 * DAY + 1);
    await c.pool.redrawCommittee(0);
    await expect(finalizeWith(c, [0], m.slice(0, 3))).to.be.revertedWithCustomError(c.pool, "BadSignatures");
    const m2 = (await c.pool.committeeOf(0)).map((a) => byAddr(c, a));
    await expect(finalizeWith(c, [0], m2.slice(0, 3))).to.emit(c.pool, "Finalized");
  });

  it("引き直しは最大2回まで。登録者が少なくて除外後に足りなければ引き直せない", async () => {
    const c = await loadFixture(setup);
    await drawn(c);                    // 8人から4人 → 引き直しは残り4人(ちょうど足りる)
    await time.increase(2 * DAY + 1);
    await c.pool.redrawCommittee(0);
    await time.increase(2 * DAY + 1);
    await c.pool.redrawCommittee(0);   // 2回目: 直前の委員会だけが除かれる
    await time.increase(2 * DAY + 1);
    await expect(c.pool.redrawCommittee(0)).to.be.revertedWithCustomError(c.pool, "BadArgs"); // 上限
  });

  it("登録者が足りない場合は引き直せない", async () => {
    const c = await loadFixture(setup);
    await registerAll(c, c.regs.slice(0, 5));           // 5人から4人 → 残り1人
    await openRound(c);
    await c.pool.drawAudit(0);
    await time.increase(2 * DAY + 1);
    await expect(c.pool.redrawCommittee(0)).to.be.revertedWithCustomError(c.pool, "NotEnoughValidators");
  });

  it("確定済み・未抽選のラウンドは引き直せない", async () => {
    const c = await loadFixture(setup);
    await registerAll(c);
    await openRound(c);
    await expect(c.pool.redrawCommittee(0)).to.be.revertedWithCustomError(c.pool, "NotOpen"); // 未抽選
    await c.pool.drawAudit(0);
    const m = (await c.pool.committeeOf(0)).map((a) => byAddr(c, a));
    await finalizeWith(c, [0], m.slice(0, 3));
    await time.increase(2 * DAY + 1);
    await expect(c.pool.redrawCommittee(0)).to.be.revertedWithCustomError(c.pool, "NotOpen");
  });
});
