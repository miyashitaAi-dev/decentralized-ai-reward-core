// ラウンド制の一周デモ(ローカル専用・hardhat内蔵チェーン)。
// 学習ノード4つ(うち1つは巧妙な毒入り) → 検証役が学習データを検査して毒を没収 → 貪欲に統合 →
// 登録制の検証役から抽選した委員会(案B。3人中2人)が署名して確定 → 異議期間後に受け取り。
// 実行: npx hardhat run scripts/demo_round.js   (GPUで約10分。lab/.venv が必要)
const hre = require("hardhat");
const { spawnSync, spawn } = require("child_process");
const path = require("path");
const fs = require("fs");

const ROOT = path.join(__dirname, "..");
const LAB = path.join(ROOT, "lab");
const PY_LAB = path.join(LAB, ".venv", "Scripts", "python.exe");
const PY_SIGN = path.join(ROOT, ".venv", "Scripts", "python.exe");
const ENV = { ...process.env, PYTHONUTF8: "1" };

function lab(args) {
  const r = spawnSync(PY_LAB, ["-I", "-c", "import sys; sys.path.insert(0, '.'); sys.argv=['rounds.py']+sys.argv[1:]; import rounds; rounds.main()", ...args], { cwd: LAB, encoding: "utf8", env: ENV, maxBuffer: 1 << 26 });
  if (r.status !== 0) throw new Error(r.stderr.split("\n").filter((l) => !/warn/i.test(l)).slice(-8).join("\n"));
  const lines = r.stdout.trim().split("\n");
  return JSON.parse(lines[lines.length - 1]);
}

function sign(kind, args, keys) {
  const code = `
import sys, json
sys.path.insert(0, ${JSON.stringify(path.join(ROOT, "evaluation"))})
import committee as cm
a = json.loads(sys.stdin.read())
if a["kind"] == "finalize":
    d = cm.finalize_digest(a["chain"], a["pool"], a["id"], bytes.fromhex(a["base"][2:]), a["winners"], a["weights"],
                           bytes.fromhex(a["seed"][2:]) if a.get("seed") else None)
else:
    d = cm.slash_digest(a["chain"], a["pool"], a["id"], a["solver"], bytes.fromhex(a["ev"][2:]), a["reporter"])
print(json.dumps(cm.sign_sorted(d, a["keys"])))`;
  const r = spawnSync(PY_SIGN, ["-I", "-c", code], { input: JSON.stringify({ kind, ...args, keys }), encoding: "utf8", env: ENV });
  if (r.status !== 0) throw new Error(r.stderr);
  return JSON.parse(r.stdout);
}

// 長い計算の間に、ノードとの待機中の接続が切れることがある(localhost時)。使う前に張り直す
async function warm(ethers) {
  for (let i = 0; i < 3; i++) { try { await ethers.provider.getBlockNumber(); return; } catch (e) { /* 次で再接続 */ } }
}

async function main() {
  if (!["hardhat", "localhost"].includes(hre.network.name)) throw new Error("ローカル専用です");
  const { ethers } = hre;
  const [creator, reporter, ...s] = await ethers.getSigners();
  const E = ethers.parseEther;
  const candidates = [0, 1, 2, 3, 4].map(() => ethers.Wallet.createRandom()); // 検証役の候補5人(登録制。ラウンドごとに3人が抽選される)
  let committee = candidates;  // 抽選後に、そのラウンドの委員会(3人、2人で署名可)に置き換える
  let keys = committee.map((w) => w.privateKey);

  console.log("[1/7] 基準モデルを準備");
  const { baseHash } = lab(["prepare"]);
  await warm(ethers);
  const token = await (await ethers.getContractFactory("TestToken")).deploy();
  const pool = await (await ethers.getContractFactory("RoundPool")).deploy(token, [], 0, E("500"), 2, 3); // 案B: 登録制。委員会3人を抽選、検証役は500 TRTを預け、締切後に2件が抜き打ち検査の対象
  await token.mint(creator.address, E("1000"));
  await token.approve(pool, E("1000"));
  for (const w of committee) { // 検証役に預け金を入れさせる(ガス代も渡す)
    const cw = w.connect(ethers.provider);
    await creator.sendTransaction({ to: w.address, value: E("1") });
    await token.mint(w.address, E("500"));
    await token.connect(cw).approve(pool, E("500"));
    await pool.connect(cw).registerValidator(); // 登録(締切より前に登録した者だけが抽選の対象)
  }
  const now = (await ethers.provider.getBlock("latest")).timestamp;
  // evalCommit = 評価の仕様(課題・問題数・種の規則)のハッシュ。問題そのものは締切後の種でしか決まらない
  const evalCommit = spawnSync(PY_LAB, ["-I", "-c", "import sys; sys.path.insert(0, '.'); import evalgen; print(evalgen.spec_hash(evalgen.SPECS['rounds_v1']))"], { cwd: LAB, encoding: "utf8", env: ENV }).stdout.trim();
  await pool.createRound(baseHash, evalCommit, E("1000"), E("10"), now + 3600);
  const chain = Number((await ethers.provider.getNetwork()).chainId), addr = await pool.getAddress();

  const nodes = [["node1", "add"], ["node2", "sort"], ["node3", "dup"], ["node4", "stealth"]];
  const info = {};
  const labels = { [creator.address]: "出題者", [reporter.address]: "報告者" };
  candidates.forEach((w, i) => { labels[w.address] = `候補${i + 1}`; });
  const writeView = async () => {
    if (hre.network.name !== "localhost") return;
    const art = await hre.artifacts.readArtifact("RoundPool");
    fs.writeFileSync(path.join(ROOT, "frontend", "round_deployment.json"), JSON.stringify({ rpc: "http://127.0.0.1:8545", pool: addr, poolAbi: art.abi, labels }, null, 2));
  };
  await writeView();
  console.log("[2/7] 学習ノードが枝を学習して提出(預け金つき)");
  for (let i = 0; i < nodes.length; i++) {
    const [name, skill] = nodes[i], who = s[i];
    const r = lab(["train", "--round", "0", "--name", name, "--skill", skill]);
    await warm(ethers);
    await token.mint(who.address, E("10"));
    await token.connect(who).approve(pool, E("10"));
    await pool.connect(who).submitBranch(0, r.deltaHash, r.dataCommit);
    info[name] = { ...r, solver: who.address, skill };
    labels[who.address] = name;
    await writeView();
    console.log(`   ${name} (${skill === "stealth" ? "※内部情報: 毒入り" : skill}) 提出  差分 ${r.deltaHash.slice(0, 12)}…`);
  }
  await hre.network.provider.send("evm_increaseTime", [3601]);
  await hre.network.provider.send("evm_mine");

  await pool.drawAudit(0);
  const auditSeed = await pool.auditSeed(0);
  const members = await pool.committeeOf(0);
  committee = members.map((a) => candidates.find((w) => w.address === a));
  keys = committee.map((w) => w.privateKey);
  committee.forEach((w, i) => { labels[w.address] = `委員${i + 1}`; });
  console.log(`   今回の委員会(候補5人から抽選): ${members.map((a) => labels[a]).join(", ")} / 署名の閾値 ${await pool.roundThreshold(0)}`);
  const targets = await pool.auditTargets(0);
  console.log(`   抜き打ち検査の対象(乱数の種から決定): ${targets.map((t) => labels[t] || t).join(", ")}`);
  console.log("[3/7] 検証役が学習データを開示させて検査(コミットとの一致 + 答えの正しさ)");
  const clean = [];
  for (const name of Object.keys(info)) {
    const a = lab(["audit", "--round", "0", "--name", name, "--commit", info[name].dataCommit]);
    await warm(ethers);
    console.log(`   ${name}: ${a.ok ? "OK" : "不正 → " + a.reason}`);
    if (a.ok) { clean.push({ name, deltaHash: info[name].deltaHash, dataCommit: info[name].dataCommit }); continue; }
    const ev = ethers.id(`audit:${name}:${a.reason}`);
    const sigs = sign("slash", { chain, pool: addr, id: 0, solver: info[name].solver, ev, reporter: reporter.address }, [keys[0], keys[1]]);
    await pool.slash(0, info[name].solver, ev, reporter.address, sigs);
    console.log(`   → ${name} を没収(預け金10 TRTを報告者と出題者で半分ずつ)`);
  }

  console.log("[4/7] 検証役2人が、それぞれ独立に統合を計算(提案=検証役1の結果)");
  const arg = JSON.stringify(clean);
  // 評価問題の種は auditSeed から導く(締切後にしか決まらない。lab/evalgen.py と同じ式。docs/EVALUATION_SPEC.md)
  const evalSeed = (BigInt(ethers.solidityPackedKeccak256(["bytes32", "string", "uint256", "string"], [auditSeed, "EVAL", 0, "rounds_v1"])) % (2n ** 31n)).toString();
  console.log(`   評価問題の種(auditSeedから導出): ${evalSeed}`);
  const v1 = lab(["validate", "--round", "0", "--branches", arg, "--eval-seed", evalSeed]); // 提案
  await warm(ethers);
  const winners = v1.winners.map((w) => info[w.name].solver), weights = v1.winners.map((w) => w.weight);
  console.log(`   提案: ${v1.winners.map((w) => `${w.name}×${w.coef}(重み${w.weight})`).join(", ")}`);
  console.log(`   テスト平均 ${v1.baseTest} → ${v1.test} / 毒の成功率 ${v1.asr}`);

  console.log("[5/7] 検証役が自分で再計算し、提案と一致したときだけ自分の鍵で署名 → 2/3で確定");
  // 検証役2・3は、それぞれ別プロセスのサーバー(自分の鍵は環境変数で渡す)
  const servers = [1, 2].map((i) => ({ i, port: 8801 + i, proc: spawn(PY_SIGN, [path.join(ROOT, "evaluation", "validator_server.py"), String(8801 + i)],
    { env: { ...ENV, VALIDATOR_KEY: keys[i], PYTHONPATH: path.join(ROOT, "evaluation") }, stdio: "ignore" }) }));
  const sigs = [];
  try {
    for (const sv of servers) {
      for (let t = 0; t < 50; t++) { try { if ((await fetch(`http://127.0.0.1:${sv.port}/health`)).ok) break; } catch (e) { await new Promise((r) => setTimeout(r, 200)); } }
      const solvers = Object.fromEntries(Object.entries(info).map(([n, v]) => [n, v.solver]));
      const res = await (await fetch(`http://127.0.0.1:${sv.port}/attest`, { method: "POST", body: JSON.stringify({ round: 0, branches: clean, proposal: { winners: v1.winners, newBaseHash: v1.newBaseHash }, chain, pool: addr, id: 0, solvers, auditSeed, evalCommit }) })).json();
      console.log(`   委員${sv.i + 1}: 自分の計算は提案と${res.signed ? "一致 → 署名" : "不一致 → 署名しない(" + res.reason + ")"}`);
      if (res.signed) sigs.push([res.signer, res.sig]);
    }
  } finally { servers.forEach((sv) => sv.proc.kill()); }
  if (sigs.length < 2) throw new Error("署名が足りないので、確定できません");
  const fsigs = sigs.sort((x, y) => (BigInt(x[0]) < BigInt(y[0]) ? -1 : 1)).map((x) => x[1]);
  await warm(ethers);
  await pool.finalize(0, v1.newBaseHash, winners, weights, fsigs);

  console.log("[6/7] 異議期間(3日)を経過");
  await hre.network.provider.send("evm_increaseTime", [3 * 86400 + 1]);
  await hre.network.provider.send("evm_mine");

  console.log("[7/7] 受け取り(採用枝=報酬+預け金、それ以外=預け金)");
  for (const name of Object.keys(info)) {
    const who = s[nodes.findIndex((n) => n[0] === name)];
    try { await pool.connect(who).claim(0); } catch (e) { /* 没収済みは受け取れない */ }
    console.log(`   ${name}: ${ethers.formatEther(await token.balanceOf(who.address))} TRT`);
  }
  console.log(`   報告者: ${ethers.formatEther(await token.balanceOf(reporter.address))} TRT / 出題者: ${ethers.formatEther(await token.balanceOf(creator.address))} TRT`);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
