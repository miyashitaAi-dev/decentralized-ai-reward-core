// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {MessageHashUtils} from "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";

/// タスク出題 → 解答提出 → 評価者の署名付き結果で確定 → 上位者が報酬を受け取る。
/// - 報酬は出題時にエスクローされる(出題者でも後から抜けない)。
/// - 評価はオフチェーン(evaluation/)で行い、評価者の署名だけをオンチェーンで検証する。
/// - 当選者は提出者の上位 WINNER_PERCENT% 以内(最低1人)。配分は重み比例。受け取りはpull方式。
contract TaskRewardPool is ReentrancyGuard {
    using SafeERC20 for IERC20;

    uint256 public constant WINNER_PERCENT = 30;
    uint256 public constant EVAL_TIMEOUT = 7 days; // 締切後これを過ぎて未確定なら出題者が返金可
    uint256 public constant MAX_SUBMISSIONS = 200;

    enum Status { Open, Finalized, Refunded }

    struct Task {
        address creator;
        uint64 deadline;
        Status status;
        uint256 reward;
        string title;
        address[] solvers;
    }

    IERC20 public immutable token;
    address public immutable evaluator;

    Task[] private _tasks;
    mapping(uint256 => mapping(address => bytes32)) public resultHashOf; // taskId => solver => hash
    mapping(uint256 => mapping(address => uint256)) public claimable;    // taskId => solver => amount

    event TaskCreated(uint256 indexed taskId, address indexed creator, uint256 reward, uint64 deadline, string title);
    event Submitted(uint256 indexed taskId, address indexed solver, bytes32 resultHash);
    event Finalized(uint256 indexed taskId, address[] winners, uint256[] amounts);
    event Claimed(uint256 indexed taskId, address indexed solver, uint256 amount);
    event Refunded(uint256 indexed taskId, uint256 amount);

    error BadArgs();
    error NotOpen();
    error TooLate();
    error TooEarly();
    error AlreadySubmitted();
    error TooManySubmissions();
    error BadSignature();
    error NotWinnerSet();
    error NothingToClaim();
    error NotCreator();

    constructor(IERC20 _token, address _evaluator) {
        if (address(_token) == address(0) || _evaluator == address(0)) revert BadArgs();
        token = _token;
        evaluator = _evaluator;
    }

    function taskCount() external view returns (uint256) { return _tasks.length; }

    function getTask(uint256 id) external view returns (
        address creator, uint64 deadline, Status status, uint256 reward, string memory title, uint256 submissions
    ) {
        Task storage t = _tasks[id];
        return (t.creator, t.deadline, t.status, t.reward, t.title, t.solvers.length);
    }

    function solversOf(uint256 id) external view returns (address[] memory) { return _tasks[id].solvers; }

    /// 当選枠の上限。
    function maxWinners(uint256 submissions) public pure returns (uint256) {
        uint256 n = (submissions * WINNER_PERCENT) / 100;
        return n == 0 ? 1 : n;
    }

    function createTask(string calldata title, uint256 reward, uint64 deadline) external nonReentrant returns (uint256 id) {
        if (reward == 0 || deadline <= block.timestamp || bytes(title).length == 0) revert BadArgs();
        token.safeTransferFrom(msg.sender, address(this), reward);
        id = _tasks.length;
        Task storage t = _tasks.push();
        t.creator = msg.sender;
        t.deadline = deadline;
        t.reward = reward;
        t.title = title;
        emit TaskCreated(id, msg.sender, reward, deadline, title);
    }

    function submit(uint256 id, bytes32 resultHash) external {
        Task storage t = _tasks[id];
        if (t.status != Status.Open) revert NotOpen();
        if (block.timestamp >= t.deadline) revert TooLate();
        if (resultHash == bytes32(0)) revert BadArgs();
        if (resultHashOf[id][msg.sender] != bytes32(0)) revert AlreadySubmitted();
        if (t.solvers.length >= MAX_SUBMISSIONS) revert TooManySubmissions();
        resultHashOf[id][msg.sender] = resultHash;
        t.solvers.push(msg.sender);
        emit Submitted(id, msg.sender, resultHash);
    }

    /// 評価者が署名する対象。チェーンID・コントラクト・タスクを含めるのでリプレイ不可。
    function resultDigest(uint256 id, address[] calldata winners, uint256[] calldata weights) public view returns (bytes32) {
        return keccak256(abi.encode(block.chainid, address(this), id, winners, weights));
    }

    /// 締切後に誰でも呼べる。署名が正しく、当選者が提出者で、人数が枠内なら確定する。
    function finalize(uint256 id, address[] calldata winners, uint256[] calldata weights, bytes calldata sig) external nonReentrant {
        Task storage t = _tasks[id];
        if (t.status != Status.Open) revert NotOpen();
        if (block.timestamp < t.deadline) revert TooEarly();

        uint256 n = winners.length;
        if (n == 0 || n != weights.length || n > maxWinners(t.solvers.length)) revert NotWinnerSet();

        bytes32 digest = MessageHashUtils.toEthSignedMessageHash(resultDigest(id, winners, weights));
        if (ECDSA.recover(digest, sig) != evaluator) revert BadSignature();

        uint256 totalWeight = _checkWinners(id, winners, weights);
        t.status = Status.Finalized;
        uint256[] memory amounts = _allocate(id, t.reward, winners, weights, totalWeight);
        emit Finalized(id, winners, amounts);
    }

    function _checkWinners(uint256 id, address[] calldata winners, uint256[] calldata weights) private view returns (uint256 total) {
        for (uint256 i = 0; i < winners.length; i++) {
            if (weights[i] == 0 || resultHashOf[id][winners[i]] == bytes32(0)) revert NotWinnerSet();
            for (uint256 j = 0; j < i; j++) if (winners[j] == winners[i]) revert NotWinnerSet();
            total += weights[i];
        }
    }

    function _allocate(
        uint256 id, uint256 reward, address[] calldata winners, uint256[] calldata weights, uint256 totalWeight
    ) private returns (uint256[] memory amounts) {
        uint256 n = winners.length;
        amounts = new uint256[](n);
        uint256 paid;
        for (uint256 i = 0; i < n; i++) {
            uint256 a = i == n - 1 ? reward - paid : (reward * weights[i]) / totalWeight; // 端数は最後の人へ
            amounts[i] = a;
            paid += a;
            claimable[id][winners[i]] = a;
        }
    }

    function claim(uint256 id) external nonReentrant {
        uint256 amount = claimable[id][msg.sender];
        if (amount == 0) revert NothingToClaim();
        claimable[id][msg.sender] = 0;
        token.safeTransfer(msg.sender, amount);
        emit Claimed(id, msg.sender, amount);
    }

    /// 提出ゼロで締切を過ぎた、または締切+EVAL_TIMEOUTを過ぎても未確定なら、出題者が返金できる。
    function refund(uint256 id) external nonReentrant {
        Task storage t = _tasks[id];
        if (msg.sender != t.creator) revert NotCreator();
        if (t.status != Status.Open) revert NotOpen();
        bool noSubmissions = block.timestamp >= t.deadline && t.solvers.length == 0;
        bool timedOut = block.timestamp >= uint256(t.deadline) + EVAL_TIMEOUT;
        if (!noSubmissions && !timedOut) revert TooEarly();
        t.status = Status.Refunded;
        token.safeTransfer(t.creator, t.reward);
        emit Refunded(id, t.reward);
    }
}
