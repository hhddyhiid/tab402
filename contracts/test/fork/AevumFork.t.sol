// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {IERC20Metadata} from "@openzeppelin/contracts/token/ERC20/extensions/IERC20Metadata.sol";
import {SpendTab} from "../../src/SpendTab.sol";
import {SpendTabFactory} from "../../src/SpendTabFactory.sol";

/// @notice Integration tests against the live QDay Aevum testnet state (chain 44005): the real
///         tUSD8 token, real holders, real chain id. Run with
///         `forge test --match-path 'test/fork/*'` and an `AEVUM_RPC` override if needed.
contract AevumForkTest is Test {
    /// @dev Official tUSD8 on Aevum Testnet (6 decimals), see qday.io/official-links.
    IERC20 internal constant TUSD8 = IERC20(0x456569838f1d43009A91ebA4263147Afd7233483);
    /// @dev Canonical ERC-4337 v0.7 EntryPoint, deployed on Aevum Testnet.
    address internal constant ENTRYPOINT_V07 = 0x0000000071727De22E5E9d8BAf0edAc6f37da032;
    /// @dev A real tUSD8 holder on the live chain, used as the funding source on the fork.
    address internal constant REAL_HOLDER = 0x94ef5dB164e7BBf4149e298c5588C035Ea8E9C05;

    SpendTab internal tab;
    SpendTabFactory internal factory;

    uint256 internal constant OWNER_PK = 0xA11CE;
    uint256 internal constant AGENT_PK = 0xB0B;
    address internal owner = vm.addr(OWNER_PK);
    address internal agent = vm.addr(AGENT_PK);
    address internal merchant = makeAddr("forkMerchant");

    function setUp() public {
        string memory rpc = vm.envOr("AEVUM_RPC", string("https://rpc-test.qday.info"));
        vm.createSelectFork(rpc);
        assertEq(block.chainid, 44005, "fork must be QDay Aevum testnet");
        factory = new SpendTabFactory(TUSD8);
        vm.prank(owner);
        tab = SpendTab(factory.createTab());
    }

    function testForkRealTokenShape() public view {
        assertEq(IERC20Metadata(address(TUSD8)).decimals(), 6, "tUSD8 decimals");
        assertEq(IERC20Metadata(address(TUSD8)).symbol(), "tUSD8");
        assertGt(TUSD8.totalSupply(), 0);
        assertGt(ENTRYPOINT_V07.code.length, 0, "ERC-4337 EntryPoint present");
    }

    function testForkChargeMovesRealTusd8() public {
        uint256 holderBefore = TUSD8.balanceOf(REAL_HOLDER);
        assertGt(holderBefore, 5e6, "real holder has tUSD8 on Aevum");

        // fund the tab from a real holder (fork-only prank), then charge the merchant
        vm.startPrank(REAL_HOLDER);
        TUSD8.approve(address(tab), 3e6);
        tab.deposit(3e6);
        vm.stopPrank();

        SpendTab.Policy memory p = SpendTab.Policy({
            perChargeCap: 500_000,
            windowCap: 1_200_000,
            totalCap: 2_000_000,
            epochLength: 3600,
            expiresAt: uint64(block.timestamp + 7 days),
            allowDelegate: true,
            label: keccak256("fork-agent")
        });
        vm.prank(owner);
        uint16 id = tab.openSession(agent, 0, p, new address[](0));

        uint128 amount = 250_000; // 0.25 tUSD8
        bytes32 orderId = keccak256("fork-order-1");
        uint256 deadline = block.timestamp + 600;
        bytes32 digest = tab.chargeDigest(id, merchant, amount, orderId, deadline, keccak256("api-call"));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);

        // the merchant relays the agent's signature; the agent never touches gas
        vm.prank(merchant);
        tab.charge(id, merchant, amount, orderId, deadline, keccak256("api-call"), abi.encodePacked(r, s, v));

        assertEq(TUSD8.balanceOf(merchant), amount, "merchant paid in real tUSD8");
        assertEq(tab.balance(), 3e6 - amount);
        assertEq(TUSD8.balanceOf(REAL_HOLDER), holderBefore - 3e6);
        assertEq(tab.session(id).totalSpent, amount);
    }

    function testForkPolicyStillAppliesToRealToken() public {
        vm.startPrank(REAL_HOLDER);
        TUSD8.approve(address(tab), 3e6);
        tab.deposit(3e6);
        vm.stopPrank();

        SpendTab.Policy memory p = SpendTab.Policy({
            perChargeCap: 100_000,
            windowCap: 200_000,
            totalCap: 200_000,
            epochLength: 3600,
            expiresAt: uint64(block.timestamp + 1 days),
            allowDelegate: false,
            label: keccak256("fork-capped")
        });
        vm.prank(owner);
        uint16 id = tab.openSession(agent, 0, p, new address[](0));

        bytes32 orderId = keccak256("too-big");
        uint256 deadline = block.timestamp + 600;
        bytes32 digest = tab.chargeDigest(id, merchant, 300_000, orderId, deadline, bytes32(0));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);

        vm.expectRevert(abi.encodeWithSelector(SpendTab.PerChargeCapExceeded.selector, id, 300_000, 100_000));
        tab.charge(id, merchant, 300_000, orderId, deadline, bytes32(0), abi.encodePacked(r, s, v));
    }
}
