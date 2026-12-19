// Python(evaluation/committee.py)が作った委員会の署名を、RoundPool が実際に受け入れるかの結合テスト。
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-toolbox/network-helpers");
const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const PY = [path.join(__dirname, "..", ".venv", "Scripts", "python.exe"), path.join(__dirname, "..", ".venv", "bin", "python")].find(fs.existsSync);

function pySign(kind, args, keys) {
  const code = `
import sys, json
sys.path.insert(0, ${JSON.stringify(path.join(__dirname, "..", "evaluation"))})
import committee as cm
a = json.loads(sys.stdin.read())
if a["kind"] == "finalize":
    d = cm.finalize_digest(a["chain"], a["pool"], a["id"], bytes.fromhex(a["base"][2:]), a["winners"], a["weights"],
                           bytes.fromhex(a["seed"][2:]) if a.get("seed") else None)
else:
    d = cm.slash_digest(a["chain"], a["pool"], a["id"], a["solver"], bytes.fromhex(a["ev"][2:]), a["reporter"])
print(json.dumps({"digest": "0x" + d.hex(), "sigs": cm.sign_sorted(d, a["keys"])}))`;
  const r = spawnSync(PY, ["-I", "-c", code], { input: JSON.stringify({ kind, ...args, keys }), encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" } });
  if (r.status !== 0) throw new Error(r.stderr);
  return JSON.parse(r.stdout);
}

describe("e2e: Python委員会の署名 → RoundPool", function () {
  before(function () { if (!PY) this.skip(); });

  it("確定と没収の署名を、コントラクトが同じdigestで受け入れる", async () => {
    const [creator, reporter, ...s] = await ethers.getSigners();
    const wallets = [0, 1, 2].map(() => ethers.Wallet.createRandom()); // 検証役の鍵はテストごとに生成
    const token = await (await ethers.getContractFactory("TestToken")).deploy();
    const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, wallets.map((w) => w.address), 2, 0, 0, 0);
    await token.mint(creator.address, ethers.parseEther("1000"));
    await token.approve(pool, ethers.parseEther("1000"));
    for (const x of s.slice(0, 3)) { await token.mint(x.address, ethers.parseEther("10")); await token.connect(x).approve(pool, ethers.parseEther("10")); }
    await pool.createRound(ethers.id("b0"), ethers.id("e0"), ethers.parseEther("1000"), ethers.parseEther("10"), (await time.latest()) + 3600);
    for (let i = 0; i < 3; i++) await pool.connect(s[i]).submitBranch(0, ethers.id("d" + i), ethers.id("x" + i));
    await time.increase(3601);

    const chain = Number((await ethers.provider.getNetwork()).chainId), addr = await pool.getAddress();
    const winners = [s[0].address, s[1].address], weights = [3, 1], base = ethers.id("b1");
    const f = pySign("finalize", { chain, pool: addr, id: 0, base, winners, weights }, [wallets[0].privateKey, wallets[2].privateKey]);
    expect(f.digest).to.equal(await pool.finalizeDigest(0, base, winners, weights)); // Pythonとコントラクトのdigestが一致
    await pool.finalize(0, base, winners, weights, f.sigs);

    const ev = ethers.id("poison");
    const sl = pySign("slash", { chain, pool: addr, id: 0, solver: s[0].address, ev, reporter: reporter.address }, [wallets[0].privateKey, wallets[1].privateKey]);
    expect(sl.digest).to.equal(await pool.slashDigest(0, s[0].address, ev, reporter.address));
    await pool.slash(0, s[0].address, ev, reporter.address, sl.sigs);
    expect(await token.balanceOf(reporter.address)).to.be.gt(0n);
  });

  it("抜き打ち検査・検証役の預け金あり: Pythonの署名(乱数の種つき)をコントラクトが受け入れる", async () => {
    const [creator, ...s] = await ethers.getSigners();
    const wallets = [0, 1, 2].map(() => ethers.Wallet.createRandom());
    const VS = ethers.parseEther("500");
    const token = await (await ethers.getContractFactory("TestToken")).deploy();
    const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, wallets.map((w) => w.address), 2, VS, 2, 0);
    await token.mint(creator.address, ethers.parseEther("1000"));
    await token.approve(pool, ethers.parseEther("1000"));
    for (const x of s.slice(0, 3)) { await token.mint(x.address, ethers.parseEther("10")); await token.connect(x).approve(pool, ethers.parseEther("10")); }
    for (const w of wallets.slice(0, 2)) { // 検証役に少額のガスと預け金を渡して預けさせる
      const cw = w.connect(ethers.provider);
      await creator.sendTransaction({ to: w.address, value: ethers.parseEther("1") });
      await token.mint(w.address, VS);
      await token.connect(cw).approve(pool, VS);
      await pool.connect(cw).stakeAsValidator();
    }
    await pool.createRound(ethers.id("b0"), ethers.id("e0"), ethers.parseEther("1000"), ethers.parseEther("10"), (await time.latest()) + 3600);
    for (let i = 0; i < 3; i++) await pool.connect(s[i]).submitBranch(0, ethers.id("d" + i), ethers.id("x" + i));
    await time.increase(3601);
    await pool.drawAudit(0);
    const seed = await pool.auditSeed(0);
    const chain = Number((await ethers.provider.getNetwork()).chainId), addr = await pool.getAddress();
    const winners = [s[0].address], weights = [1], base = ethers.id("b1");
    const f = pySign("finalize", { chain, pool: addr, id: 0, base, winners, weights, seed }, [wallets[0].privateKey, wallets[1].privateKey]);
    expect(f.digest).to.equal(await pool.finalizeDigest(0, base, winners, weights));
    await pool.finalize(0, base, winners, weights, f.sigs);
    expect((await pool.getRound(0)).newBaseHash).to.equal(base);
  });
});
