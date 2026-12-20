// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {MessageHashUtils} from "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";

/// 分散学習のラウンド制報酬プール(ローカル実験用。監査なし。実資金で使わないこと)。
///
/// 流れ: 出題者がラウンドを開く(基準モデルのハッシュ・評価問題のコミット・報酬)
///   → ノードが預け金つきで「枝」(学習差分のハッシュ + 学習データのコミット)を提出
///   → 締切後、検証役の委員会(threshold人以上の署名)が「採用する枝・重み・次の基準モデル」を確定
///   (確定の前に、検証役が学習データを検査して毒入りを見つければ、署名つきで没収して候補から外せる)
///   → 異議申し立て期間(CHALLENGE_WINDOW)に、毒入りなどが見つかれば委員会の署名つきで没収(slash)
///   → 期間が過ぎたら、採用された枝は報酬を、全員が預け金を受け取れる。
/// 評価・統合そのものはオフチェーン(lab/ の貪欲法)で行い、結果への署名だけをここで検証する。
contract RoundPool is ReentrancyGuard {
    using SafeERC20 for IERC20;

    uint256 public constant CHALLENGE_WINDOW = 3 days;
    uint256 public constant EVAL_TIMEOUT = 7 days;
    uint256 public constant MAX_SUBMISSIONS = 100;
    uint256 public constant CHALLENGE_BOND = 5 ether;   // 誰でも出せる異議の預け金
    uint256 public constant RESOLVE_TIMEOUT = 2 days;   // 委員会が応答しないとき、異議者が預け金を取り戻せるまでの時間

    enum Status { Open, Finalized, Refunded }

    struct Round {
        address creator;
        uint64 submitDeadline;
        uint64 finalizedAt;
        Status status;
        uint256 reward;
        uint256 stake;
        bytes32 baseHash;
        bytes32 evalCommit;
        bytes32 newBaseHash;
        address[] solvers;
    }

    struct Challenge {
        address challenger;
        address solver;
        uint256 roundId;
        bytes32 evidence;
        uint64 openedAt;
        bool resolved;
    }

    struct Branch {
        bytes32 deltaHash;
        bytes32 dataCommit;
        bool claimed;
        bool slashed;
    }

    uint256 public constant SIGNER_PENALTY_BPS = 5000; // 不正な枝を通した署名者は、預け金の50%を失う(報告者へ)

    IERC20 public immutable token;
    uint256 public immutable threshold;
    /// 検証役が署名するために預ける額(0なら預け金なし=従来の動き)。
    uint256 public immutable validatorStake;
    /// 締切後に抜き打ち検査の対象にする枝の数(0なら抜き打ちなし=従来の動き)。
    uint256 public immutable auditCount;
    /// 案B: 0より大きいと「登録制+ラウンドごとの抽選委員会」になる(固定の検証役は使わない)。
    uint256 public immutable committeeSize;
    uint256 public constant MAX_REGISTRY = 100;
    uint256 public constant COMMITTEE_TIMEOUT = 2 days; // 委員会が確定しないとき、引き直せるまでの時間
    uint256 public constant MAX_REDRAWS = 2;
    uint256 public constant LOCK_AFTER_DRAW = 7 days + 3 days; // 抽選されたら、EVAL_TIMEOUT + CHALLENGE_WINDOW まで引き出せない
    address[] private _validators;
    mapping(address => bool) public isValidator;

    Round[] private _rounds;
    mapping(uint256 => mapping(address => Branch)) public branchOf;
    mapping(uint256 => mapping(address => uint256)) public rewardOf;

    Challenge[] private _challenges;
    mapping(uint256 => mapping(address => uint256)) public pendingChallenges; // 未決の異議の数

    // 検証役の預け金・抜き打ち検査
    mapping(address => uint256) public staked;
    mapping(address => uint64) public lockedUntil;       // この時刻まで預け金を引き出せない
    mapping(uint256 => address[]) private _signersOf;    // 確定に署名した検証役
    mapping(uint256 => bytes32) public auditSeed;        // 抜き打ち検査の乱数の種(締切後に一度だけ決まる)

    // 案B: 登録簿と、ラウンドごとの委員会
    address[] private _registry;
    mapping(address => uint64) public registeredAt;      // 0 = 未登録
    mapping(uint256 => address[]) private _committee;
    mapping(uint256 => mapping(address => bool)) public isCommittee;
    mapping(uint256 => uint64) public committeeDrawnAt;
    mapping(uint256 => uint256) public redraws;
    mapping(uint256 => uint256) public roundThreshold;   // そのラウンドの署名の閾値(委員会の2/3、切り上げ)

    event RoundCreated(uint256 indexed id, address indexed creator, bytes32 baseHash, uint256 reward, uint256 stake, uint64 submitDeadline);
    event BranchSubmitted(uint256 indexed id, address indexed solver, bytes32 deltaHash, bytes32 dataCommit);
    event Finalized(uint256 indexed id, bytes32 newBaseHash, address[] winners, uint256[] rewards);
    event Slashed(uint256 indexed id, address indexed solver, bytes32 evidenceHash, address reporter, uint256 amount);
    event Claimed(uint256 indexed id, address indexed solver, uint256 amount);
    event Refunded(uint256 indexed id, uint256 amount);
    event ValidatorStaked(address indexed validator, uint256 amount);
    event ValidatorWithdrew(address indexed validator, uint256 amount);
    event SignerPenalized(uint256 indexed id, address indexed validator, uint256 amount, address reporter);
    event AuditDrawn(uint256 indexed id, bytes32 seed);
    event ValidatorRegistered(address indexed validator, uint256 amount);
    event ValidatorUnregistered(address indexed validator);
    event CommitteeRedrawn(uint256 indexed id, uint256 count);
    event CommitteeDrawn(uint256 indexed id, address[] members, uint256 threshold);
    event ChallengeOpened(uint256 indexed cid, uint256 indexed id, address indexed solver, address challenger, bytes32 evidence);
    event ChallengeResolved(uint256 indexed cid, bool upheld);

    error BadArgs();
    error NotOpen();
    error TooLate();
    error TooEarly();
    error AlreadySubmitted();
    error TooManySubmissions();
    error BadSignatures();
    error NotWinnerSet();
    error NothingToClaim();
    error NotCreator();
    error NotFinalized();
    error WindowClosed();
    error NotStaked();
    error StillLocked();
    error AuditNotDrawn();
    error AlreadyDrawn();
    error ChallengePending();
    error NotEnoughValidators();
    error NotInCommittee();

    constructor(
        IERC20 _token, address[] memory validators_, uint256 _threshold,
        uint256 _validatorStake, uint256 _auditCount, uint256 _committeeSize
    ) {
        if (address(_token) == address(0)) revert BadArgs();
        if (_committeeSize > 0) {
            // 案B: 固定の検証役は持たない。預け金が必須で、委員会は3人以上。
            if (validators_.length != 0 || _validatorStake == 0 || _committeeSize < 3 || _committeeSize > MAX_REGISTRY) revert BadArgs();
        } else if (_threshold == 0 || _threshold > validators_.length) {
            revert BadArgs();
        }
        token = _token;
        threshold = _threshold;
        validatorStake = _validatorStake;
        auditCount = _auditCount;
        committeeSize = _committeeSize;
        for (uint256 i = 0; i < validators_.length; i++) {
            address v = validators_[i];
            if (v == address(0) || isValidator[v]) revert BadArgs();
            isValidator[v] = true;
            _validators.push(v);
        }
    }

    // ---- 参照 ----
    function validators() external view returns (address[] memory) { return _validators; }
    function roundCount() external view returns (uint256) { return _rounds.length; }
    function solversOf(uint256 id) external view returns (address[] memory) { return _rounds[id].solvers; }

    function getRound(uint256 id) external view returns (
        address creator, uint64 submitDeadline, uint64 finalizedAt, Status status,
        uint256 reward, uint256 stake, bytes32 baseHash, bytes32 evalCommit, bytes32 newBaseHash, uint256 submissions
    ) {
        Round storage r = _rounds[id];
        return (r.creator, r.submitDeadline, r.finalizedAt, r.status, r.reward, r.stake,
                r.baseHash, r.evalCommit, r.newBaseHash, r.solvers.length);
    }

    /// 委員会が署名する対象。チェーンID・コントラクト・用途の名前を含めるので、流用できない。
    function finalizeDigest(uint256 id, bytes32 newBaseHash, address[] calldata winners, uint256[] calldata weights)
        public view returns (bytes32)
    {
        if (auditCount == 0 && committeeSize == 0) {
            return keccak256(abi.encode(block.chainid, address(this), "FINALIZE", id, newBaseHash, winners, weights));
        }
        // 抜き打ち検査ありのときは、乱数の種も署名する(検査対象を見てから署名したことになる)。
        bytes32 set = keccak256(abi.encode(winners, weights));
        return keccak256(abi.encode(block.chainid, address(this), "FINALIZE_AUDIT", id, newBaseHash, set, auditSeed[id]));
    }

    /// 没収の署名対象。報告者のアドレスを含めるので、他人に横取りされない。
    function slashDigest(uint256 id, address solver, bytes32 evidenceHash, address reporter) public view returns (bytes32) {
        return keccak256(abi.encode(block.chainid, address(this), "SLASH", id, solver, evidenceHash, reporter));
    }

    // ---- ラウンドの開始と提出 ----
    function createRound(bytes32 baseHash, bytes32 evalCommit, uint256 reward, uint256 stake, uint64 submitDeadline)
        external nonReentrant returns (uint256 id)
    {
        if (baseHash == 0 || evalCommit == 0 || reward == 0 || stake == 0 || submitDeadline <= block.timestamp) revert BadArgs();
        token.safeTransferFrom(msg.sender, address(this), reward);
        id = _rounds.length;
        Round storage r = _rounds.push();
        r.creator = msg.sender;
        r.submitDeadline = submitDeadline;
        r.reward = reward;
        r.stake = stake;
        r.baseHash = baseHash;
        r.evalCommit = evalCommit;
        emit RoundCreated(id, msg.sender, baseHash, reward, stake, submitDeadline);
    }

    /// 枝(学習差分のハッシュ + 学習データのコミット)を、預け金とともに提出する。
    function submitBranch(uint256 id, bytes32 deltaHash, bytes32 dataCommit) external nonReentrant {
        Round storage r = _rounds[id];
        if (r.status != Status.Open) revert NotOpen();
        if (block.timestamp >= r.submitDeadline) revert TooLate();
        if (deltaHash == 0 || dataCommit == 0) revert BadArgs();
        if (branchOf[id][msg.sender].deltaHash != 0) revert AlreadySubmitted();
        if (r.solvers.length >= MAX_SUBMISSIONS) revert TooManySubmissions();
        token.safeTransferFrom(msg.sender, address(this), r.stake);
        branchOf[id][msg.sender] = Branch(deltaHash, dataCommit, false, false);
        r.solvers.push(msg.sender);
        emit BranchSubmitted(id, msg.sender, deltaHash, dataCommit);
    }

    // ---- 確定 ----
    function finalize(
        uint256 id, bytes32 newBaseHash, address[] calldata winners, uint256[] calldata weights, bytes[] calldata sigs
    ) external nonReentrant {
        Round storage r = _rounds[id];
        if (r.status != Status.Open) revert NotOpen();
        if (block.timestamp < r.submitDeadline) revert TooEarly();
        uint256 n = winners.length;
        if (newBaseHash == 0 || n == 0 || n != weights.length || n > r.solvers.length) revert NotWinnerSet();
        if ((auditCount > 0 || committeeSize > 0) && auditSeed[id] == 0) revert AuditNotDrawn();
        address[] memory signers = _checkSigs(id, finalizeDigest(id, newBaseHash, winners, weights), sigs);

        uint256 total = _checkWinners(id, winners, weights);
        r.status = Status.Finalized;
        r.finalizedAt = uint64(block.timestamp);
        r.newBaseHash = newBaseHash;
        for (uint256 i = 0; i < signers.length; i++) {
            _signersOf[id].push(signers[i]);
            uint64 until = uint64(block.timestamp + CHALLENGE_WINDOW);
            if (lockedUntil[signers[i]] < until) lockedUntil[signers[i]] = until; // 異議期間が終わるまで引き出せない
        }
        uint256[] memory amounts = _allocate(id, r.reward, winners, weights, total);
        emit Finalized(id, newBaseHash, winners, amounts);
    }

    function _checkWinners(uint256 id, address[] calldata winners, uint256[] calldata weights) private view returns (uint256 total) {
        for (uint256 i = 0; i < winners.length; i++) {
            Branch storage b = branchOf[id][winners[i]];
            if (weights[i] == 0 || b.deltaHash == 0 || b.slashed) revert NotWinnerSet();
            for (uint256 j = 0; j < i; j++) if (winners[j] == winners[i]) revert NotWinnerSet();
            total += weights[i];
        }
    }

    function _allocate(uint256 id, uint256 reward, address[] calldata winners, uint256[] calldata weights, uint256 total)
        private returns (uint256[] memory amounts)
    {
        uint256 n = winners.length;
        amounts = new uint256[](n);
        uint256 paid;
        for (uint256 i = 0; i < n; i++) {
            uint256 a = i == n - 1 ? reward - paid : (reward * weights[i]) / total; // 端数は最後の人へ
            amounts[i] = a;
            paid += a;
            rewardOf[id][winners[i]] = a;
        }
    }

    /// threshold人以上の異なる検証役の署名があるか(署名はアドレスの昇順=重複なし)。署名者を返す。
    /// 預け金が必須の設定では、預け金を預けていない検証役の署名は数えない。
    /// 案Bでは、署名者はそのラウンドの抽選された委員会に限り、閾値も委員会の人数から決まる。
    function _checkSigs(uint256 id, bytes32 digest, bytes[] calldata sigs) private view returns (address[] memory signers) {
        bool drawn = committeeSize > 0;
        uint256 need = threshold;
        uint256 cap = _validators.length;
        if (drawn) {
            cap = _committee[id].length;
            if (cap == 0) revert AuditNotDrawn();
            need = roundThreshold[id];
        }
        if (sigs.length < need || sigs.length > cap) revert BadSignatures();
        bytes32 h = MessageHashUtils.toEthSignedMessageHash(digest);
        signers = new address[](sigs.length);
        address last = address(0);
        for (uint256 i = 0; i < sigs.length; i++) {
            address s = ECDSA.recover(h, sigs[i]);
            if (drawn ? !isCommittee[id][s] : !isValidator[s]) revert BadSignatures();
            if (s <= last) revert BadSignatures();
            if (validatorStake > 0 && staked[s] < validatorStake) revert NotStaked();
            signers[i] = s;
            last = s;
        }
    }

    // ---- 検証役の預け金 ----
    function stakeAsValidator() external nonReentrant {
        if (committeeSize > 0 || !isValidator[msg.sender] || validatorStake == 0 || staked[msg.sender] >= validatorStake) revert BadArgs();
        uint256 add = validatorStake - staked[msg.sender];
        token.safeTransferFrom(msg.sender, address(this), add);
        staked[msg.sender] += add;
        emit ValidatorStaked(msg.sender, add);
    }

    /// 署名した確定の異議期間がすべて終わってから、残りの預け金を引き出せる。
    function withdrawValidatorStake() external nonReentrant {
        uint256 amount = staked[msg.sender];
        if (amount == 0) revert BadArgs();
        if (block.timestamp < lockedUntil[msg.sender]) revert StillLocked();
        staked[msg.sender] = 0;
        _unregister(msg.sender); // 案B: 預け金がなければ登録簿にも残らない
        token.safeTransfer(msg.sender, amount);
        emit ValidatorWithdrew(msg.sender, amount);
    }

    // ---- 案B: 登録簿 ----
    /// 預け金を入れて候補になる。罰則で預け金が減って登録から外れた者は、不足分を足して戻れる。
    function registerValidator() external nonReentrant {
        if (committeeSize == 0) revert BadArgs();
        if (staked[msg.sender] >= validatorStake && registeredAt[msg.sender] != 0) revert BadArgs();
        if (registeredAt[msg.sender] == 0 && _registry.length >= MAX_REGISTRY) revert BadArgs();
        uint256 add = staked[msg.sender] >= validatorStake ? 0 : validatorStake - staked[msg.sender];
        if (add > 0) token.safeTransferFrom(msg.sender, address(this), add);
        staked[msg.sender] += add;
        if (registeredAt[msg.sender] == 0) {
            registeredAt[msg.sender] = uint64(block.timestamp);
            _registry.push(msg.sender);
        }
        emit ValidatorRegistered(msg.sender, add);
    }

    /// 登録簿から外れる(今後の抽選に入らない)。預け金は withdrawValidatorStake で、ロックが解けてから。
    function unregisterValidator() external {
        if (registeredAt[msg.sender] == 0) revert BadArgs();
        _unregister(msg.sender);
    }

    function _unregister(address v) private {
        if (registeredAt[v] == 0) return;
        registeredAt[v] = 0;
        uint256 n = _registry.length;
        for (uint256 i = 0; i < n; i++) {
            if (_registry[i] == v) {
                _registry[i] = _registry[n - 1];
                _registry.pop();
                break;
            }
        }
        emit ValidatorUnregistered(v);
    }

    function registry() external view returns (address[] memory) { return _registry; }
    function committeeOf(uint256 id) external view returns (address[] memory) { return _committee[id]; }

    /// 締切の前に登録した候補だけが抽選の対象(締切後に急いで登録して、抽選に入ることはできない)。
    function _drawCommittee(uint256 id, bytes32 seed, uint64 deadline) private {
        uint256 n = _registry.length;
        address[] memory pool = new address[](n);
        uint256 m;
        for (uint256 i = 0; i < n; i++) {
            address v = _registry[i];
            // 引き直しのときは、前の委員会の人(isCommittee が残っている)を除く
            if (registeredAt[v] < deadline && staked[v] >= validatorStake && !isCommittee[id][v]) pool[m++] = v;
        }
        if (m < committeeSize) revert NotEnoughValidators();
        address[] storage old = _committee[id];
        for (uint256 i = 0; i < old.length; i++) isCommittee[id][old[i]] = false;
        delete _committee[id];
        committeeDrawnAt[id] = uint64(block.timestamp);
        // 部分シャッフルで、重複なしに committeeSize 人を選ぶ。
        uint64 until = uint64(block.timestamp + LOCK_AFTER_DRAW);
        for (uint256 k = 0; k < committeeSize; k++) {
            uint256 j = k + uint256(keccak256(abi.encode(seed, "COMMITTEE", k))) % (m - k);
            (pool[k], pool[j]) = (pool[j], pool[k]);
            address member = pool[k];
            _committee[id].push(member);
            isCommittee[id][member] = true;
            if (lockedUntil[member] < until) lockedUntil[member] = until;
        }
        uint256 t = (2 * committeeSize + 2) / 3; // 2/3 を切り上げ
        roundThreshold[id] = t;
        emit CommitteeDrawn(id, _committee[id], t);
    }

    /// 委員会が COMMITTEE_TIMEOUT のあいだ確定しなければ、誰でも引き直せる(前の委員は除く。最大 MAX_REDRAWS 回)。
    /// 署名の対象(auditSeed を含む)は変わらない。前の委員の署名は無効になり、新しい委員会の署名が必要。
    function redrawCommittee(uint256 id) external {
        Round storage r = _rounds[id];
        if (committeeSize == 0) revert BadArgs();
        if (r.status != Status.Open || _committee[id].length == 0) revert NotOpen();
        if (block.timestamp < uint256(committeeDrawnAt[id]) + COMMITTEE_TIMEOUT) revert TooEarly();
        if (redraws[id] >= MAX_REDRAWS) revert BadArgs();
        redraws[id] += 1;
        bytes32 seed = keccak256(abi.encode(auditSeed[id], "REDRAW", redraws[id], blockhash(block.number - 1)));
        _drawCommittee(id, seed, r.submitDeadline);
        emit CommitteeRedrawn(id, redraws[id]);
    }

    function signersOf(uint256 id) external view returns (address[] memory) { return _signersOf[id]; }

    // ---- 抜き打ち検査 ----
    /// 締切後に一度だけ、乱数の種を決める(誰でも呼べる)。直前のブロックのハッシュを使う。
    function drawAudit(uint256 id) external {
        Round storage r = _rounds[id];
        if (auditCount == 0 && committeeSize == 0) revert BadArgs();
        if (r.status != Status.Open) revert NotOpen();
        if (block.timestamp < r.submitDeadline) revert TooEarly();
        if (auditSeed[id] != 0) revert AlreadyDrawn();
        // 乱数の種: 直前のブロックハッシュ + RANDAO(PoSチェーンの prevrandao) + 全提出者の枝のコミット。
        // 提出者のコミットは締切前に確定しているので、後から呼ぶ側が選べない材料が混ざる。
        bytes32 commits;
        for (uint256 i = 0; i < r.solvers.length; i++) {
            Branch storage b = branchOf[id][r.solvers[i]];
            commits = keccak256(abi.encode(commits, r.solvers[i], b.deltaHash, b.dataCommit));
        }
        bytes32 seed = keccak256(abi.encode(blockhash(block.number - 1), block.prevrandao, commits, id, r.solvers.length));
        auditSeed[id] = seed == 0 ? bytes32(uint256(1)) : seed;
        emit AuditDrawn(id, auditSeed[id]);
        if (committeeSize > 0) _drawCommittee(id, auditSeed[id], r.submitDeadline);
    }

    /// 乱数の種から決まる、抜き打ち検査の対象の枝(提出者より多くは返さない。重複なし)。
    function auditTargets(uint256 id) public view returns (address[] memory targets) {
        bytes32 seed = auditSeed[id];
        address[] storage sol = _rounds[id].solvers;
        if (seed == 0 || sol.length == 0) return new address[](0);
        uint256 k = auditCount < sol.length ? auditCount : sol.length;
        targets = new address[](k);
        bool[] memory used = new bool[](sol.length);
        uint256 found;
        uint256 nonce;
        while (found < k) {
            uint256 idx = uint256(keccak256(abi.encode(seed, nonce++))) % sol.length;
            if (used[idx]) continue;
            used[idx] = true;
            targets[found++] = sol[idx];
        }
    }

    // ---- 異議申し立て(没収) ----
    /// 委員会が「この枝は不正(毒入りなど)」と署名した場合、異議期間内に没収できる。
    /// 預け金と報酬は、報告者と出題者で半分ずつ。
    function slash(uint256 id, address solver, bytes32 evidenceHash, address reporter, bytes[] calldata sigs)
        external nonReentrant
    {
        Round storage r = _rounds[id];
        // 確定前(締切後)に検査で見つけた枝も、確定後の異議期間内に見つけた枝も没収できる。
        if (r.status == Status.Refunded) revert NotFinalized();
        if (r.status == Status.Open) {
            if (block.timestamp < r.submitDeadline) revert TooEarly();
        } else if (block.timestamp >= uint256(r.finalizedAt) + CHALLENGE_WINDOW) {
            revert WindowClosed();
        }
        Branch storage b = branchOf[id][solver];
        if (b.deltaHash == 0 || b.slashed || reporter == address(0)) revert BadArgs();
        _checkSigs(id, slashDigest(id, solver, evidenceHash, reporter), sigs);
        _doSlash(id, solver, evidenceHash, reporter);
    }

    function _doSlash(uint256 id, address solver, bytes32 evidenceHash, address reporter) private {
        Round storage r = _rounds[id];
        branchOf[id][solver].slashed = true;
        uint256 amount = r.stake + rewardOf[id][solver];
        // 確定の後に、採用された枝の不正が見つかった: 確定に署名した検証役が、預け金の一部を失う。
        uint256 penaltyTotal;
        if (r.status == Status.Finalized && rewardOf[id][solver] > 0 && validatorStake > 0) {
            address[] storage ss = _signersOf[id];
            for (uint256 i = 0; i < ss.length; i++) {
                uint256 pen = (staked[ss[i]] * SIGNER_PENALTY_BPS) / 10000;
                if (pen == 0) continue;
                staked[ss[i]] -= pen;
                if (staked[ss[i]] < validatorStake) _unregister(ss[i]); // 預け金が足りなければ、登録から外れる
                penaltyTotal += pen;
                emit SignerPenalized(id, ss[i], pen, reporter);
            }
        }
        uint256 half = amount / 2;
        token.safeTransfer(reporter, half + penaltyTotal);
        token.safeTransfer(r.creator, amount - half);
        emit Slashed(id, solver, evidenceHash, reporter, amount);
    }

    // ---- 誰でも出せる異議(異議用の預け金つき) ----
    /// 異議期間内なら誰でも、預け金(CHALLENGE_BOND)を添えて異議を出せる。
    /// 委員会が「妥当」と署名すれば没収が実行され、預け金は返る。「却下」なら預け金は出題者へ。
    /// 委員会が RESOLVE_TIMEOUT 内に応答しなければ、異議者は預け金を取り戻せる(沈黙で握りつぶせない)。
    /// 異議が未決の間は、その枝の提出者は受け取れない。
    function openChallenge(uint256 id, address solver, bytes32 evidenceHash) external nonReentrant returns (uint256 cid) {
        Round storage r = _rounds[id];
        if (r.status != Status.Finalized) revert NotFinalized();
        if (block.timestamp >= uint256(r.finalizedAt) + CHALLENGE_WINDOW) revert WindowClosed();
        Branch storage b = branchOf[id][solver];
        if (b.deltaHash == 0 || b.slashed || evidenceHash == 0) revert BadArgs();
        token.safeTransferFrom(msg.sender, address(this), CHALLENGE_BOND);
        cid = _challenges.length;
        _challenges.push(Challenge(msg.sender, solver, id, evidenceHash, uint64(block.timestamp), false));
        pendingChallenges[id][solver] += 1;
        emit ChallengeOpened(cid, id, solver, msg.sender, evidenceHash);
    }

    function resolveDigest(uint256 cid, bool upheld) public view returns (bytes32) {
        Challenge storage c = _challenges[cid];
        return keccak256(abi.encode(block.chainid, address(this), "RESOLVE", cid, c.roundId, c.solver, c.evidence, c.challenger, upheld));
    }

    function resolveChallenge(uint256 cid, bool upheld, bytes[] calldata sigs) external nonReentrant {
        Challenge storage c = _challenges[cid];
        if (c.resolved) revert BadArgs();
        _checkSigs(c.roundId, resolveDigest(cid, upheld), sigs);
        c.resolved = true;
        pendingChallenges[c.roundId][c.solver] -= 1;
        if (upheld && !branchOf[c.roundId][c.solver].slashed) {
            token.safeTransfer(c.challenger, CHALLENGE_BOND);
            _doSlash(c.roundId, c.solver, c.evidence, c.challenger);
        } else if (upheld) {
            token.safeTransfer(c.challenger, CHALLENGE_BOND); // すでに別経路で没収済み: 預け金は返す
        } else {
            token.safeTransfer(_rounds[c.roundId].creator, CHALLENGE_BOND);
        }
        emit ChallengeResolved(cid, upheld);
    }

    function reclaimChallengeBond(uint256 cid) external nonReentrant {
        Challenge storage c = _challenges[cid];
        if (c.resolved) revert BadArgs();
        if (block.timestamp < uint256(c.openedAt) + RESOLVE_TIMEOUT) revert TooEarly();
        c.resolved = true;
        pendingChallenges[c.roundId][c.solver] -= 1;
        token.safeTransfer(c.challenger, CHALLENGE_BOND);
        emit ChallengeResolved(cid, false);
    }

    function challengeCount() external view returns (uint256) { return _challenges.length; }
    function getChallenge(uint256 cid) external view returns (address challenger, address solver, uint256 roundId, bytes32 evidence, uint64 openedAt, bool resolved) {
        Challenge storage c = _challenges[cid];
        return (c.challenger, c.solver, c.roundId, c.evidence, c.openedAt, c.resolved);
    }

    // ---- 受け取り・返金 ----
    /// 採用された枝は報酬 + 預け金、それ以外は預け金を、異議期間の後に受け取る。
    function claim(uint256 id) external nonReentrant {
        Round storage r = _rounds[id];
        if (r.status == Status.Open) revert NotFinalized();
        if (r.status == Status.Finalized && block.timestamp < uint256(r.finalizedAt) + CHALLENGE_WINDOW) revert TooEarly();
        Branch storage b = branchOf[id][msg.sender];
        if (b.deltaHash == 0 || b.claimed || b.slashed) revert NothingToClaim();
        if (pendingChallenges[id][msg.sender] > 0) revert ChallengePending();
        b.claimed = true;
        uint256 amount = r.stake + rewardOf[id][msg.sender];
        token.safeTransfer(msg.sender, amount);
        emit Claimed(id, msg.sender, amount);
    }

    /// 提出ゼロで締切を過ぎた、または締切+EVAL_TIMEOUTを過ぎても未確定なら、出題者が報酬を取り戻す。
    /// 提出者は、その後 claim で預け金を取り戻せる。
    function refund(uint256 id) external nonReentrant {
        Round storage r = _rounds[id];
        if (msg.sender != r.creator) revert NotCreator();
        if (r.status != Status.Open) revert NotOpen();
        bool none = block.timestamp >= r.submitDeadline && r.solvers.length == 0;
        bool timedOut = block.timestamp >= uint256(r.submitDeadline) + EVAL_TIMEOUT;
        if (!none && !timedOut) revert TooEarly();
        r.status = Status.Refunded;
        token.safeTransfer(r.creator, r.reward);
        emit Refunded(id, r.reward);
    }
}
