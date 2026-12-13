// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";

/// ローカル実験用トークン。誰でもmintできるので実ネットワークでは使わない。
contract TestToken is ERC20 {
    constructor() ERC20("Test Reward Token", "TRT") {}

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }
}
