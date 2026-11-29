// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Test} from "forge-std/Test.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {SpendTab} from "../src/SpendTab.sol";
import {SpendTabFactory} from "../src/SpendTabFactory.sol";

/// @dev 6-decimal test stablecoin, same shape as tUSD8 (USDC-style ERC-20).
contract MockUSD8 is ERC20 {
    constructor() ERC20("Mock USD8", "mUSD8") {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }
}

contract SpendTabTest is Test {
    SpendTab internal tab;
    SpendTabFactory internal factory;
    MockUSD8 internal token;

    uint256 internal constant OWNER_PK = 0xA11CE;
    uint256 internal constant AGENT_PK = 0xB0B;
    uint256 internal constant AGENT2_PK = 0xC0FFEE;
    address internal owner = vm.addr(OWNER_PK);
    address internal agent = vm.addr(AGENT_PK);
    address internal agent2 = vm.addr(AGENT2_PK);
    address internal merchant = makeAddr("merchant");
    address internal otherMerchant = makeAddr("otherMerchant");
    address internal attacker = makeAddr("attacker");

    uint128 internal constant PER_CHARGE = 500_000; // 0.50 tUSD8
    uint128 internal constant WINDOW_CAP = 1_200_000; // 1.20 tUSD8
    uint128 internal constant TOTAL_CAP = 2_000_000; // 2.00 tUSD8
    uint32 internal constant EPOCH = 3600; // 1 hour
    uint256 internal constant T0 = 1_800_000_000;

    function setUp() public {
        vm.warp(T0);
        token = new MockUSD8();
        factory = new SpendTabFactory(token);
        vm.prank(owner);
        tab = SpendTab(factory.createTab());

        token.mint(owner, 1_000e6);
        vm.startPrank(owner);
        token.approve(address(tab), type(uint256).max);
        tab.deposit(5e6); // 5.00 tUSD8 in the tab
        vm.stopPrank();
    }

    // -----------------------------------------------------------------
    // Helpers
    // -----------------------------------------------------------------

    function _policy(uint128 perCharge, uint128 windowCap, uint128 totalCap, uint32 epoch, uint64 expiry)
        internal
        pure
        returns (SpendTab.Policy memory p)
    {
        p = SpendTab.Policy({
            perChargeCap: perCharge,
            windowCap: windowCap,
            totalCap: totalCap,
            epochLength: epoch,
            expiresAt: expiry,
            allowDelegate: false,
            label: keccak256("demo-agent")
        });
    }

    function _openRoot(uint256 keyPk, bool allowDelegate) internal returns (uint16 id) {
        SpendTab.Policy memory p =
            _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(block.timestamp + 7 days));
        p.allowDelegate = allowDelegate;
        vm.prank(owner);
        id = tab.openSession(vm.addr(keyPk), 0, p);
    }

    function _openRootWithDelegate(uint256 keyPk) internal returns (uint16 id) {
        return _openRoot(keyPk, true);
    }

    function _sig(uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId, uint256 deadline)
        internal
        view
        returns (bytes memory)
    {
        bytes32 digest = tab.chargeDigest(sid, payee, amount, orderId, deadline);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(keyPk, digest);
        return abi.encodePacked(r, s, v);
    }

    /// @dev Sign first, then charge. (Never build the signature inside an `expectRevert` call:
    ///      the view call would consume the expectation.)
    function _charge(uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId) internal {
        uint256 deadline = block.timestamp + 300;
        bytes memory sig = _sig(keyPk, sid, payee, amount, orderId, deadline);
        tab.charge(sid, payee, amount, orderId, deadline, bytes32(0), sig);
    }

    function __chargeRevert(bytes memory err, uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId)
        internal
    {
        uint256 deadline = block.timestamp + 300;
        bytes memory sig = _sig(keyPk, sid, payee, amount, orderId, deadline);
        vm.expectRevert(err);
        tab.charge(sid, payee, amount, orderId, deadline, bytes32(0), sig);
    }

    function __chargeAnyRevert(uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId)
        internal
    {
        uint256 deadline = block.timestamp + 300;
        bytes memory sig = _sig(keyPk, sid, payee, amount, orderId, deadline);
        vm.expectRevert();
        tab.charge(sid, payee, amount, orderId, deadline, bytes32(0), sig);
    }

    // -----------------------------------------------------------------
    // Funding
    // -----------------------------------------------------------------

    function testDepositMovesFunds() public {
        assertEq(tab.balance(), 5e6);
        vm.startPrank(otherMerchant);
        token.mint(otherMerchant, 1e6);
        token.approve(address(tab), type(uint256).max);
        tab.deposit(1e6);
        vm.stopPrank();
        assertEq(tab.balance(), 6e6, "anyone may top up");
    }

    function testDepositZeroReverts() public {
        vm.expectRevert(SpendTab.ZeroAmount.selector);
        vm.prank(owner);
        tab.deposit(0);
    }

    function testWithdrawOnlyOwner() public {
        vm.expectRevert(SpendTab.NotOwner.selector);
        vm.prank(attacker);
        tab.withdraw(1e6);

        uint256 before = token.balanceOf(owner);
        vm.prank(owner);
        tab.withdraw(1e6);
        assertEq(token.balanceOf(owner) - before, 1e6);
        assertEq(tab.balance(), 4e6);
    }

    function testWithdrawMoreThanBalanceReverts() public {
        vm.expectRevert(abi.encodeWithSelector(SpendTab.InsufficientBalance.selector, 6e6, 5e6));
        vm.prank(owner);
        tab.withdraw(6e6);
    }

    // -----------------------------------------------------------------
    // Opening sessions
    // -----------------------------------------------------------------

    function testOpenRootOnlyOwner() public {
        SpendTab.Policy memory p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.NotOwner.selector);
        vm.prank(attacker);
        tab.openSession(agent, 0, p);
    }

    function testOpenSessionRejectsBadPolicies() public {
        uint64 expiry = uint64(T0 + 1 days);

        SpendTab.Policy memory p = _policy(0, WINDOW_CAP, TOTAL_CAP, EPOCH, expiry);
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p);

        p = _policy(PER_CHARGE, 100, TOTAL_CAP, EPOCH, expiry); // per charge > window cap
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p);

        p = _policy(PER_CHARGE, WINDOW_CAP, 100, EPOCH, expiry); // window > total
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p);

        p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, 10, expiry); // epoch too short
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p);

        p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 - 1)); // already expired
        vm.prank(owner);
        vm.expectRevert(SpendTab.ExpiryInPast.selector);
        tab.openSession(agent, 0, p);

        p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, expiry);
        vm.prank(owner);
        vm.expectRevert(SpendTab.ZeroAddress.selector);
        tab.openSession(address(0), 0, p);
    }

    function testSessionCountAndView() public {
        uint16 id = _openRoot(AGENT_PK, false);
        assertEq(id, 1);
        assertEq(tab.sessionCount(), 1);
        SpendTab.Session memory s = tab.session(id);
        assertEq(s.key, agent);
        assertEq(s.perChargeCap, PER_CHARGE);
        assertEq(s.windowCap, WINDOW_CAP);
        assertEq(s.totalCap, TOTAL_CAP);
        assertEq(s.epochLength, EPOCH);
        assertTrue(s.active);
        assertEq(s.parent, 0);
    }

    // -----------------------------------------------------------------
    // Charging: happy path and replay
    // -----------------------------------------------------------------

    function testChargeHappyPath() public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint128 amount = 300_000; // 0.30
        bytes32 orderId = keccak256("order-1");
        uint256 deadline = block.timestamp + 300;
        bytes memory sig = _sig(AGENT_PK, id, merchant, amount, orderId, deadline);

        vm.expectEmit(true, true, true, true);
        emit SpendTab.Charged(id, merchant, amount, orderId, agent, amount, amount, bytes32(0));
        // the relayer is the merchant, not the agent: any third party may submit a signature
        vm.prank(merchant);
        tab.charge(id, merchant, amount, orderId, deadline, bytes32(0), sig);

        assertEq(token.balanceOf(merchant), amount);
        assertEq(tab.balance(), 5e6 - amount);
        assertTrue(tab.orderUsed(id, orderId));
        SpendTab.Session memory s = tab.session(id);
        assertEq(s.windowSpent, amount);
        assertEq(s.totalSpent, amount);
    }

    function testChargeReplayReverts() public {
        uint16 id = _openRoot(AGENT_PK, false);
        bytes32 orderId = keccak256("order-1");
        _charge(AGENT_PK, id, merchant, 100_000, orderId);
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.OrderAlreadyUsed.selector, id, orderId),
            AGENT_PK,
            id,
            merchant,
            100_000,
            orderId
        );
    }

    function testChargeWithExpiredDeadlineReverts() public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint256 deadline = block.timestamp - 1;
        bytes32 orderId = keccak256("late");
        bytes memory sig = _sig(AGENT_PK, id, merchant, 100_000, orderId, deadline);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.DeadlineExpired.selector, deadline));
        tab.charge(id, merchant, 100_000, orderId, deadline, bytes32(0), sig);
    }

    function testChargeWithWrongSignerReverts() public {
        uint16 id = _openRoot(AGENT_PK, false);
        // signed by agent2, who holds no session
        __chargeRevert(abi.encodeWithSelector(SpendTab.BadSignature.selector), AGENT2_PK, id, merchant, 100_000, keccak256("o"));
    }

    function testSignatureDoesNotTransferToAnotherPayee() public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint256 deadline = block.timestamp + 300;
        bytes32 orderId = keccak256("order-1");
        bytes memory signature = _sig(AGENT_PK, id, merchant, 100_000, orderId, deadline);
        // the payee and amount are part of the signed struct, so the same signature cannot be
        // replayed at another payee
        vm.expectRevert(SpendTab.BadSignature.selector);
        tab.charge(id, otherMerchant, 100_000, orderId, deadline, bytes32(0), signature);
    }

    function testChargeZeroAmountAndZeroPayeeRevert() public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint256 deadline = block.timestamp + 300;
        bytes32 oid = keccak256("a");

        bytes memory sigZeroAmount = _sig(AGENT_PK, id, merchant, 0, oid, deadline);
        vm.expectRevert(SpendTab.ZeroAmount.selector);
        tab.charge(id, merchant, 0, oid, deadline, bytes32(0), sigZeroAmount);

        bytes32 oid2 = keccak256("b");
        bytes memory sigZeroPayee = _sig(AGENT_PK, id, address(0), 1, oid2, deadline);
        vm.expectRevert(SpendTab.ZeroAddress.selector);
        tab.charge(id, address(0), 1, oid2, deadline, bytes32(0), sigZeroPayee);
    }

    function testUnknownSessionReverts() public {
        uint256 deadline = block.timestamp + 300;
        bytes32 oid = keccak256("x");
        bytes memory sig = _sig(AGENT_PK, 42, merchant, 1, oid, deadline);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.UnknownSession.selector, 42));
        tab.charge(42, merchant, 1, oid, deadline, bytes32(0), sig);
    }

    // -----------------------------------------------------------------
    // Caps
    // -----------------------------------------------------------------

    function testPerChargeCap() public {
        uint16 id = _openRoot(AGENT_PK, false);
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.PerChargeCapExceeded.selector, id, PER_CHARGE + 1, PER_CHARGE),
            AGENT_PK,
            id,
            merchant,
            PER_CHARGE + 1,
            keccak256("big")
        );
    }

    function testWindowCapAndRollover() public {
        uint16 id = _openRoot(AGENT_PK, false);
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("1"));
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("2"));
        assertEq(tab.session(id).windowSpent, 1_000_000);

        // 0.30 more would take the window to 1.30 > 1.20
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.WindowCapExceeded.selector, id, 300_000, WINDOW_CAP),
            AGENT_PK,
            id,
            merchant,
            300_000,
            keccak256("3")
        );

        // the next window resets the counter
        vm.warp(block.timestamp + EPOCH);
        _charge(AGENT_PK, id, merchant, 300_000, keccak256("4"));
        SpendTab.Session memory s = tab.session(id);
        assertEq(s.windowSpent, 300_000);
        assertEq(s.totalSpent, 1_300_000);
    }

    function testTotalCap() public {
        uint16 id = _openRoot(AGENT_PK, false);
        // window rollovers would allow 4.80 over a day, but the lifetime cap is 2.00
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("a1"));
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("a2"));
        vm.warp(block.timestamp + EPOCH);
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("b1"));
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("b2"));

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.TotalCapExceeded.selector, id, 100_000, TOTAL_CAP),
            AGENT_PK,
            id,
            merchant,
            100_000,
            keccak256("c1")
        );
    }

    function testSessionExpiry() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.warp(block.timestamp + 8 days);
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.SessionExpired.selector, id), AGENT_PK, id, merchant, 1, keccak256("late")
        );
    }

    function testPayeeAllowlist() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.prank(owner);
        tab.setPayeeAllowed(id, merchant, true);

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.PayeeNotAllowed.selector, id, otherMerchant),
            AGENT_PK,
            id,
            otherMerchant,
            100_000,
            keccak256("nope")
        );

        _charge(AGENT_PK, id, merchant, 100_000, keccak256("yes"));
        assertEq(token.balanceOf(merchant), 100_000);

        // only the owner may edit the allowlist
        vm.expectRevert(SpendTab.NotOwner.selector);
        vm.prank(attacker);
        tab.setPayeeAllowed(id, attacker, true);
    }

    function testInsufficientTabBalance() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.prank(owner);
        tab.withdraw(4_700_000); // leave 0.30 in the tab

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.InsufficientBalance.selector, 400_000, 300_000),
            AGENT_PK,
            id,
            merchant,
            400_000,
            keccak256("drained")
        );
    }

    // -----------------------------------------------------------------
    // Revocation
    // -----------------------------------------------------------------

    function testRevokedSessionBlocksCharges() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.prank(owner);
        tab.revokeSession(id);

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.SessionInactive.selector, id), AGENT_PK, id, merchant, 1, keccak256("after")
        );
    }

    function testAgentCanRevokeItself() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.prank(agent);
        tab.revokeSession(id);
        assertFalse(tab.session(id).active);
    }

    function testThirdPartyCannotRevoke() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.expectRevert(SpendTab.NotRevocable.selector);
        vm.prank(attacker);
        tab.revokeSession(id);
    }

    // -----------------------------------------------------------------
    // Delegation
    // -----------------------------------------------------------------

    function testDelegationRequiresFlag() public {
        uint16 root = _openRoot(AGENT_PK, false);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 500_000, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(abi.encodeWithSelector(SpendTab.DelegateNotAllowed.selector, root));
        vm.prank(agent);
        tab.openSession(agent2, root, p);
    }

    function testOnlyParentKeyMayOpenChild() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 500_000, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.NotSessionKey.selector);
        vm.prank(attacker);
        tab.openSession(agent2, root, p);
    }

    function testChildCannotBeBroaderThanParent() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);

        SpendTab.Policy memory p = _policy(PER_CHARGE + 1, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        vm.prank(agent);
        tab.openSession(agent2, root, p);

        p = _policy(100_000, 100_000, TOTAL_CAP + 1, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        vm.prank(agent);
        tab.openSession(agent2, root, p);
    }

    function testChildSpendDebitsParent() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(200_000, 500_000, 500_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p);

        _charge(AGENT2_PK, child, merchant, 200_000, keccak256("sub-1"));
        assertEq(tab.session(root).windowSpent, 200_000, "parent window debited");
        assertEq(tab.session(root).totalSpent, 200_000, "parent total debited");
        assertEq(tab.session(child).windowSpent, 200_000);

        // the child's own per-charge cap still applies
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.PerChargeCapExceeded.selector, child, 300_000, 200_000),
            AGENT2_PK,
            child,
            merchant,
            300_000,
            keccak256("sub-2")
        );
    }

    function testChildSharesParentWindowBudget() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        // the child's own caps are wide enough for 0.30; only the parent's window refuses it
        SpendTab.Policy memory p = _policy(500_000, 500_000, 500_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p);

        // the parent spends 1.00 directly; the child's 0.30 would push the parent window to
        // 1.30 > 1.20, so the *parent's* limit refuses the child's charge
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("p1"));
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("p2"));

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.WindowCapExceeded.selector, root, 300_000, WINDOW_CAP),
            AGENT2_PK,
            child,
            merchant,
            300_000,
            keccak256("c1")
        );
    }

    function testRevokingParentKillsDirectChildren() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 300_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p);

        vm.prank(owner);
        tab.revokeSession(root);
        assertFalse(tab.session(child).active, "direct child deactivated");

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.SessionInactive.selector, child), AGENT2_PK, child, merchant, 1, keccak256("x")
        );
    }

    function testDeepDescendantBlockedByRevokedAncestor() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(400_000, 1_000_000, 1_500_000, EPOCH, uint64(T0 + 1 days));
        p.allowDelegate = true;
        vm.prank(agent);
        uint16 mid = tab.openSession(agent2, root, p);

        address leafKey = vm.addr(0xDEAD);
        vm.prank(agent2);
        uint16 leaf = tab.openSession(leafKey, mid, p);

        uint256 deepPk = 0xBEEF;
        address deepKey = vm.addr(deepPk);
        SpendTab.Policy memory dp = _policy(100_000, 200_000, 200_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(leafKey);
        uint16 deep = tab.openSession(deepKey, leaf, dp);

        // revoke the middle session: it cascades to its direct child `leaf`, not to `deep`
        vm.prank(agent2);
        tab.revokeSession(mid);
        assertFalse(tab.session(leaf).active, "direct child deactivated");
        assertTrue(tab.session(deep).active, "deep descendant keeps its own flag");

        // ... yet the deep descendant cannot charge, because `leaf` is in its chain
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.SessionInactive.selector, leaf), deepPk, deep, merchant, 1, keccak256("gc")
        );
    }

    function testDepthLimit() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(400_000, 1_000_000, 2_000_000, EPOCH, uint64(T0 + 1 days));
        p.allowDelegate = true;

        vm.prank(agent);
        uint16 s2 = tab.openSession(vm.addr(0x1001), root, p);
        vm.prank(vm.addr(0x1001));
        uint16 s3 = tab.openSession(vm.addr(0x1002), s2, p);
        vm.prank(vm.addr(0x1002));
        uint16 s4 = tab.openSession(vm.addr(0x1003), s3, p);
        vm.prank(vm.addr(0x1003));
        uint16 s5 = tab.openSession(vm.addr(0x1004), s4, p);

        // five levels exist, but a charge is only honoured up to MAX_DEPTH (4)
        __chargeRevert(abi.encodeWithSelector(SpendTab.DepthExceeded.selector), 0x1004, s5, merchant, 1, keccak256("deep"));

        _charge(0x1003, s4, merchant, 1, keccak256("ok-depth"));
        assertEq(tab.session(root).totalSpent, 1);
    }

    // -----------------------------------------------------------------
    // Preview and remaining must agree with charge
    // -----------------------------------------------------------------

    function testPreviewCodes() public {
        uint16 root = _openRoot(AGENT_PK, false);

        (uint8 code,) = tab.preview(root, merchant, 100_000);
        assertEq(code, 0);

        (code,) = tab.preview(root, merchant, PER_CHARGE + 1);
        assertEq(code, 4, "per-charge");

        vm.prank(owner);
        tab.setPayeeAllowed(root, merchant, true);
        (code,) = tab.preview(root, otherMerchant, 100_000);
        assertEq(code, 3, "payee");

        (code,) = tab.preview(999, merchant, 100_000);
        assertEq(code, 7, "unknown");

        vm.prank(owner);
        tab.revokeSession(root);
        (code,) = tab.preview(root, merchant, 100_000);
        assertEq(code, 1, "inactive");
    }

    function testPreviewWindowAndExpiry() public {
        uint16 root = _openRoot(AGENT_PK, false);
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("1"));
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("2"));

        (uint8 code,) = tab.preview(root, merchant, 300_000);
        assertEq(code, 5, "window");

        vm.warp(block.timestamp + EPOCH);
        (code,) = tab.preview(root, merchant, 300_000);
        assertEq(code, 0, "new window");

        vm.warp(block.timestamp + 8 days);
        (code,) = tab.preview(root, merchant, 1);
        assertEq(code, 2, "expired");
    }

    function testPreviewAgreesWithChargeForEveryLimit() public {
        // per-charge
        uint16 root = _openRoot(AGENT_PK, false);
        (uint8 code,) = tab.preview(root, merchant, PER_CHARGE + 1);
        assertEq(code, 4);
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.PerChargeCapExceeded.selector, root, PER_CHARGE + 1, PER_CHARGE),
            AGENT_PK,
            root,
            merchant,
            PER_CHARGE + 1,
            keccak256("agree-1")
        );

        // window
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("a"));
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("b"));
        (code,) = tab.preview(root, merchant, 300_000);
        assertEq(code, 5);
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.WindowCapExceeded.selector, root, 300_000, WINDOW_CAP),
            AGENT_PK,
            root,
            merchant,
            300_000,
            keccak256("agree-2")
        );
    }

    function testRemaining() public {
        uint16 root = _openRoot(AGENT_PK, false);
        (uint256 w, uint256 t, uint256 pc) = tab.remaining(root);
        assertEq(w, WINDOW_CAP);
        assertEq(t, TOTAL_CAP);
        assertEq(pc, PER_CHARGE);

        _charge(AGENT_PK, root, merchant, 300_000, keccak256("1"));
        (w, t,) = tab.remaining(root);
        assertEq(w, WINDOW_CAP - 300_000);
        assertEq(t, TOTAL_CAP - 300_000);
    }

    function testRemainingOfChildIsMinOfChain() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        _charge(AGENT_PK, root, merchant, 500_000, keccak256("p"));
        SpendTab.Policy memory p = _policy(200_000, 400_000, 400_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p);

        // parent has 0.70 left in the window, the child only 0.40: the child sees the smaller
        (uint256 w,, uint256 pc) = tab.remaining(child);
        assertEq(w, 400_000, "child window cap is the tighter one");
        assertEq(pc, 200_000);
    }

    // -----------------------------------------------------------------
    // Factory
    // -----------------------------------------------------------------

    function testFactoryDeterministicAddress() public {
        address predicted = factory.computeTabAddress(attacker);
        vm.prank(attacker);
        address tabAddr = factory.createTab();
        assertEq(tabAddr, predicted);
        assertEq(factory.tabOf(attacker), predicted);
        assertEq(SpendTab(tabAddr).owner(), attacker);
        assertEq(address(SpendTab(tabAddr).token()), address(token));
    }

    function testFactoryRejectsDoubleCreateAndForeignOwner() public {
        vm.prank(attacker);
        factory.createTab();

        vm.expectRevert();
        vm.prank(attacker);
        factory.createTab();

        vm.expectRevert(SpendTabFactory.NotOwner.selector);
        vm.prank(attacker);
        factory.createTabFor(otherMerchant);
    }

    // -----------------------------------------------------------------
    // Fuzz
    // -----------------------------------------------------------------

    /// @notice Any sequence of allowed charges keeps both counters inside their caps and keeps
    ///         the tab balance equal to the deposit minus merchant receipts.
    function testFuzzChargeAccounting(uint96 raw, uint8 repeats) public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint128 amount = uint128(bound(raw, 1, PER_CHARGE));
        uint256 count = bound(repeats, 1, 12);

        uint256 paidTotal;
        for (uint256 i = 0; i < count; ++i) {
            bytes32 orderId = keccak256(abi.encode("fuzz", i));
            (uint8 code,) = tab.preview(id, merchant, amount);
            if (code == 0) {
                _charge(AGENT_PK, id, merchant, amount, orderId);
                paidTotal += amount;
            } else {
                // preview refused, so the charge must refuse too
                __chargeAnyRevert(AGENT_PK, id, merchant, amount, orderId);
                break;
            }
            SpendTab.Session memory s = tab.session(id);
            assertLe(s.windowSpent, WINDOW_CAP);
            assertLe(s.totalSpent, TOTAL_CAP);
        }
        assertEq(tab.balance() + paidTotal, 5e6);
        assertEq(token.balanceOf(merchant), paidTotal);
    }

    /// @notice Even across window rollovers, lifetime spend never exceeds the total cap.
    function testFuzzLifetimeCapHolds(uint96 raw) public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint128 amount = uint128(bound(raw, 1, PER_CHARGE));
        uint256 i;
        while (i < 40) {
            bytes32 orderId = keccak256(abi.encode("cap", i));
            (uint8 code,) = tab.preview(id, merchant, amount);
            if (code != 0) {
                vm.warp(block.timestamp + EPOCH);
                (code,) = tab.preview(id, merchant, amount);
                if (code != 0) break;
            }
            _charge(AGENT_PK, id, merchant, amount, orderId);
            ++i;
        }
        assertLe(tab.session(id).totalSpent, TOTAL_CAP);
    }

    function testFuzzChildNeverExceedsParentTotal(uint96 raw) public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(200_000, 400_000, 400_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p);

        uint128 amount = uint128(bound(raw, 1, 200_000));
        uint256 i;
        while (i < 30) {
            bytes32 orderId = keccak256(abi.encode("child", i));
            (uint8 code,) = tab.preview(child, merchant, amount);
            if (code != 0) {
                vm.warp(block.timestamp + EPOCH);
                (code,) = tab.preview(child, merchant, amount);
                if (code != 0) break;
            }
            _charge(AGENT2_PK, child, merchant, amount, orderId);
            ++i;
        }
        assertLe(tab.session(child).totalSpent, 400_000);
        assertLe(tab.session(root).totalSpent, TOTAL_CAP);
    }
}
