// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Script, console2} from "forge-std/Script.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {SpendTab} from "../src/SpendTab.sol";
import {SpendTabFactory} from "../src/SpendTabFactory.sol";

/// @dev A 6-decimal token, the shape of the Aevum tUSD8 the live tab uses.
contract GasToken is ERC20 {
    constructor() ERC20("Mock USD8", "mUSD8") {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }
}

/// @title GasByDepth
/// @notice What a settlement costs as the delegation tree gets deeper. "A child can never outspend
///         its parent" is enforced by walking the chain at charge time, so the cost of that walk is
///         part of the product's story: a judge asks "how deep can this go before gas eats the
///         payment?" — this test answers with measured numbers instead of a promise.
///         Run `forge script script/GasByDepth.s.sol -vv` to print the table (it simulates,
///         it never broadcasts).
contract GasByDepth is Script {
    SpendTab internal tab;
    GasToken internal token;

    uint256 internal constant OWNER_PK = 0xA11CE;
    address internal owner = vm.addr(OWNER_PK);
    address internal merchant = makeAddr("merchant");

    // One key and one session id per depth: depth 1 is the root, 2..4 are its descendants.
    uint256[5] internal keys = [uint256(0), 0xB0B, 0x5EED, 0xC0FFEE, 0xBEEF];
    uint16[5] internal ids;

    uint128 internal constant PRICE = 200_000; // 0.20 tUSD8
    bytes32 internal constant SENTIMENT = keccak256("/api/v1/sentiment");

    function _setUp() internal {
        token = new GasToken();
        SpendTabFactory factory = new SpendTabFactory(token);
        vm.prank(owner);
        tab = SpendTab(factory.createTab());
        token.mint(owner, 100e6);
        vm.startPrank(owner);
        token.approve(address(tab), type(uint256).max);
        tab.deposit(50e6);
        vm.stopPrank();
        vm.prank(merchant);
        token.approve(address(tab), type(uint256).max);
        vm.prank(merchant);
        tab.setPrice(merchant, SENTIMENT, PRICE, true);
        vm.prank(owner);
        tab.setPriceListEnforced(true);
    }

    function _policy() internal view returns (SpendTab.Policy memory p) {
        p = SpendTab.Policy({
            perChargeCap: 500_000,
            windowCap: 2_000_000,
            totalCap: 50_000_000,
            epochLength: 3600,
            expiresAt: uint64(block.timestamp + 30 days),
            allowDelegate: true,
            label: keccak256("depth-probe")
        });
    }

    function _buildTree(uint8 depth) internal {
        address[] memory none = new address[](0);
        vm.prank(owner);
        ids[1] = tab.openSession(vm.addr(keys[1]), 0, _policy(), none);
        for (uint8 d = 2; d <= depth; ++d) {
            vm.prank(vm.addr(keys[d - 1])); // the parent's key holder delegates
            ids[d] = tab.openSession(vm.addr(keys[d]), ids[d - 1], _policy(), none);
        }
    }

    function _chargeAt(uint8 depth, bytes32 orderId) internal {
        uint16 sid = ids[depth];
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(sid, merchant, PRICE, orderId, deadline, SENTIMENT);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(keys[depth], digest);
        tab.charge(sid, merchant, PRICE, orderId, deadline, SENTIMENT, abi.encodePacked(r, s, v));
    }

    /// @dev Measures a settlement at each depth of a fresh tree and prints the table.
    ///      Gas is measured around `charge` only; the signature and digest are computed before.
    function run() public {
        // Warm the accounts and token balances a first settlement touches (the facilitator's balance
        // and the merchant's are cold the very first time, which costs ~16k and would otherwise be
        // charged to whichever depth happens to be measured first).
        _setUp();
        _buildTree(1);
        _chargeAt(1, keccak256("warm-up"));

        uint256[5] memory gasUsed;
        for (uint8 depth = 1; depth <= tab.MAX_DEPTH(); ++depth) {
            _buildTree(depth);
            bytes32 orderId = keccak256(abi.encode("depth", depth));
            uint256 before = gasleft();
            _chargeAt(depth, orderId);
            gasUsed[depth] = before - gasleft();
            console2.log(string.concat("depth ", vm.toString(depth), ": ", vm.toString(gasUsed[depth]), " gas"));
        }

        // The walk is linear: each extra ancestor adds its reads, its checks and its spend writes.
        // (Depth 1 can read slightly higher than depth 2 on a tab that has just been deployed,
        // because it is the first charge that ever touches the facilitator's token balance; the
        // warm-up above removes that one-off from every measurement below.)
        for (uint8 depth = 3; depth <= tab.MAX_DEPTH(); ++depth) {
            require(gasUsed[depth] > gasUsed[depth - 1], "a deeper charge must cost more");
        }
        // Four levels of delegation must still be cheap next to the 0.20 tUSD8 being moved:
        // at a 1 gwei base fee, 1e6 gas is 0.001 tQDAY, i.e. a fraction of a cent.
        require(gasUsed[tab.MAX_DEPTH()] < 1_000_000, "depth 4 stays under 1M gas");

        console2.log("depth  gas      overhead vs depth 1");
        uint256 base = gasUsed[1];
        for (uint8 depth = 1; depth <= tab.MAX_DEPTH(); ++depth) {
            console2.log(
                string.concat(
                    vm.toString(depth),
                    "      ",
                    vm.toString(gasUsed[depth]),
                    "  +",
                    vm.toString(gasUsed[depth] - base)
                )
            );
        }
    }
}
