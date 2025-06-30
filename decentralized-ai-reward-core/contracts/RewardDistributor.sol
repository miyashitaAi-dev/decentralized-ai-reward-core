// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

interface IERC20 {
    function transfer(address recipient, uint256 amount) external returns (bool);
}

contract RewardDistributor {
    IERC20 public token;
    address public owner;

    constructor(address _token) {
        token = IERC20(_token);
        owner = msg.sender;
    }

    modifier onlyOwner() {
        require(msg.sender == owner, "Only owner");
        _;
    }

    struct Submission {
        address solver;
        uint256 score;
    }

    Submission[] public submissions;

    function submitResult(address solver, uint256 score) public onlyOwner {
        submissions.push(Submission(solver, score));
    }

    function distribute(uint256 totalReward) public onlyOwner {
        require(submissions.length > 0, "No submissions");

        for (uint i = 0; i < submissions.length - 1; i++) {
            for (uint j = 0; j < submissions.length - i - 1; j++) {
                if (submissions[j].score > submissions[j + 1].score) {
                    Submission memory temp = submissions[j];
                    submissions[j] = submissions[j + 1];
                    submissions[j + 1] = temp;
                }
            }
        }

        uint256 winnerCount = (submissions.length * 30) / 100;
        if (winnerCount == 0) winnerCount = 1;

        uint256 perUserReward = totalReward / winnerCount;

        for (uint i = submissions.length - winnerCount; i < submissions.length; i++) {
            token.transfer(submissions[i].solver, perUserReward);
        }

        delete submissions;
    }
}
