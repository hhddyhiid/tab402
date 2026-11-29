// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Test} from "forge-std/Test.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {SpendTab} from "../src/SpendTab.sol";
import {SpendTabFactory} from "../src/SpendTabFactory.sol";
import {IERC1271} from "@openzeppelin/contracts/interfaces/IERC1271.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";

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


/// @dev A minimal smart wallet: accepts an ECDSA signature from its designated signer.
///      Stands in for a Safe / ERC-4337 account / post-quantum wallet holding the agent key.
contract MockERC1271Wallet is IERC1271 {
    address public immutable signer;

    constructor(address signer_) {
        signer = signer_;
    }

    function isValidSignature(bytes32 hash, bytes memory signature) external view returns (bytes4) {
        (address recovered, ECDSA.RecoverError err,) = ECDSA.tryRecover(hash, signature);
        if (err == ECDSA.RecoverError.NoError && recovered == signer) return 0x1626ba7e;
        return 0xffffffff;
    }
}

contract SpendTabTest is Test {
    SpendTab internal tab;
    SpendTabFactory internal factory;
    MockUSD8 internal token;

    uint256 internal constant OWNER_PK = 0xA11CE;
    uint256 internal constant AGENT_PK = 0xB0B;
    uint256 internal constant AGENT2_PK = 0xC0FFEE;
    uint256 internal constant AGENT3_PK = 0xDEC0DE;
    address internal owner = vm.addr(OWNER_PK);
    address internal agent = vm.addr(AGENT_PK);
    address internal agent2 = vm.addr(AGENT2_PK);
    address internal agent3 = vm.addr(AGENT3_PK);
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

    function _noPayees() internal pure returns (address[] memory list) {}

    function _onePayee(address payee) internal pure returns (address[] memory list) {
        list = new address[](1);
        list[0] = payee;
    }

    function _openRoot(uint256 keyPk, bool allowDelegate) internal returns (uint16 id) {
        SpendTab.Policy memory p =
            _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(block.timestamp + 7 days));
        p.allowDelegate = allowDelegate;
        vm.prank(owner);
        id = tab.openSession(vm.addr(keyPk), 0, p, _noPayees());
    }

    function _openRootWithDelegate(uint256 keyPk) internal returns (uint16 id) {
        return _openRoot(keyPk, true);
    }

    function _sig(uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId, uint256 deadline)
        internal
        view
        returns (bytes memory)
    {
        bytes32 digest = tab.chargeDigest(sid, payee, amount, orderId, deadline, bytes32(0));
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
        tab.openSession(agent, 0, p, _noPayees());
    }

    function testOpenSessionRejectsBadPolicies() public {
        uint64 expiry = uint64(T0 + 1 days);

        SpendTab.Policy memory p = _policy(0, WINDOW_CAP, TOTAL_CAP, EPOCH, expiry);
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p, _noPayees());

        p = _policy(PER_CHARGE, 100, TOTAL_CAP, EPOCH, expiry); // per charge > window cap
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p, _noPayees());

        p = _policy(PER_CHARGE, WINDOW_CAP, 100, EPOCH, expiry); // window > total
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p, _noPayees());

        p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, 10, expiry); // epoch too short
        vm.prank(owner);
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.openSession(agent, 0, p, _noPayees());

        p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 - 1)); // already expired
        vm.prank(owner);
        vm.expectRevert(SpendTab.ExpiryInPast.selector);
        tab.openSession(agent, 0, p, _noPayees());

        p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, expiry);
        vm.prank(owner);
        vm.expectRevert(SpendTab.ZeroAddress.selector);
        tab.openSession(address(0), 0, p, _noPayees());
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
        tab.openSession(agent2, root, p, _noPayees());
    }

    function testOnlyParentKeyMayOpenChild() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 500_000, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.NotSessionKey.selector);
        vm.prank(attacker);
        tab.openSession(agent2, root, p, _noPayees());
    }

    function testChildCannotBeBroaderThanParent() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);

        SpendTab.Policy memory p = _policy(PER_CHARGE + 1, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        vm.prank(agent);
        tab.openSession(agent2, root, p, _noPayees());

        p = _policy(100_000, 100_000, TOTAL_CAP + 1, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        vm.prank(agent);
        tab.openSession(agent2, root, p, _noPayees());
    }

    function testChildSpendDebitsParent() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(200_000, 500_000, 500_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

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
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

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

    /// @dev Two siblings may each stay inside their own caps and still overdraw the parent: the
    ///      ancestor loop has to count their spends together against the parent's lifetime cap.
    function testTwoSiblingsCannotJointlyOverdrawTheParentBudget() public {
        SpendTab.Policy memory rootP = _policy(500_000, 1_000_000, 1_000_000, EPOCH, uint64(T0 + 7 days));
        rootP.allowDelegate = true;
        vm.prank(owner);
        uint16 root = tab.openSession(agent, 0, rootP, _noPayees());

        SpendTab.Policy memory p = _policy(300_000, 900_000, 900_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 childA = tab.openSession(agent2, root, p, _noPayees());
        vm.prank(agent);
        uint16 childB = tab.openSession(agent3, root, p, _noPayees());

        // 0.30 + 0.30 + 0.30 through one child and, after the window rolls, 0.10 through the other
        _charge(AGENT2_PK, childA, merchant, 300_000, keccak256("sib-a1"));
        _charge(AGENT3_PK, childB, merchant, 300_000, keccak256("sib-b1"));
        _charge(AGENT2_PK, childA, merchant, 300_000, keccak256("sib-a2"));
        vm.warp(block.timestamp + EPOCH + 1); // a fresh window: only the lifetime cap can still bind
        _charge(AGENT3_PK, childB, merchant, 100_000, keccak256("sib-b2"));
        assertEq(tab.session(root).totalSpent, 1_000_000, "parent total is the sum of both children");

        // each child still has room in its own 0.90 lifetime cap; only the parent refuses now
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.TotalCapExceeded.selector, root, 50_000, 1_000_000),
            AGENT2_PK,
            childA,
            merchant,
            50_000,
            keccak256("sib-a3")
        );
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.TotalCapExceeded.selector, root, 1, 1_000_000),
            AGENT3_PK,
            childB,
            merchant,
            1,
            keccak256("sib-b3")
        );
        // and preview() names the parent, so an agent can see why before signing
        (uint8 code, uint16 who) = tab.preview(childB, merchant, 1);
        assertGt(code, 0, "preview must refuse");
        assertEq(who, root, "preview names the parent that is exhausted");
    }

    function testRevokingParentBlocksDirectChildren() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 300_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

        vm.prank(owner);
        tab.revokeSession(root);

        // revoking is constant-cost: only the root flag flips, the chain check does the rest
        assertTrue(tab.session(child).active, "child keeps its own flag");

        __chargeRevert(
            abi.encodeWithSelector(SpendTab.SessionInactive.selector, root), AGENT2_PK, child, merchant, 1, keccak256("x")
        );
        (bool live, uint16 failing, uint8 code) = tab.status(child);
        assertFalse(live);
        assertEq(failing, root, "status names the revoked ancestor");
        assertEq(code, 1);
        (uint8 pcode, uint16 pfailing) = tab.preview(child, merchant, 1);
        assertEq(pcode, 1);
        assertEq(pfailing, root);
    }

    /// @dev A revoked session used to be able to keep delegating; that door is closed now.
    function testRevokedSessionCannotDelegate() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        vm.prank(owner);
        tab.revokeSession(root);

        SpendTab.Policy memory p = _policy(100_000, 300_000, 300_000, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(abi.encodeWithSelector(SpendTab.SessionInactive.selector, root));
        vm.prank(agent);
        tab.openSession(agent2, root, p, _noPayees());
    }

    function testExpiredSessionCannotDelegate() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        vm.warp(block.timestamp + 8 days);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 300_000, EPOCH, uint64(block.timestamp + 1 days));
        vm.expectRevert(abi.encodeWithSelector(SpendTab.SessionExpired.selector, root));
        vm.prank(agent);
        tab.openSession(agent2, root, p, _noPayees());
    }

    /// @dev Revocation is O(1): a key that spams 200 children cannot make it expensive.
    function testRevocationCostDoesNotGrowWithSessions() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 300_000, EPOCH, uint64(T0 + 1 days));
        vm.startPrank(agent);
        for (uint256 i = 0; i < 200; ++i) {
            tab.openSession(address(uint160(0x20000 + i)), root, p, _noPayees());
        }
        vm.stopPrank();

        uint256 before = gasleft();
        vm.prank(owner);
        tab.revokeSession(root);
        uint256 used = before - gasleft();
        assertLt(used, 40_000, "revoke stays constant-cost regardless of session count");
    }

    function testDeepDescendantBlockedByRevokedAncestor() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(400_000, 1_000_000, 1_500_000, EPOCH, uint64(T0 + 1 days));
        p.allowDelegate = true;
        vm.prank(agent);
        uint16 mid = tab.openSession(agent2, root, p, _noPayees());

        address leafKey = vm.addr(0xDEAD);
        vm.prank(agent2);
        uint16 leaf = tab.openSession(leafKey, mid, p, _noPayees());

        uint256 deepPk = 0xBEEF;
        address deepKey = vm.addr(deepPk);
        SpendTab.Policy memory dp = _policy(100_000, 200_000, 200_000, EPOCH, uint64(T0 + 1 days));
        vm.prank(leafKey);
        uint16 deep = tab.openSession(deepKey, leaf, dp, _noPayees());

        vm.prank(agent2);
        tab.revokeSession(mid);
        assertTrue(tab.session(leaf).active, "only the revoked flag flips");
        assertTrue(tab.session(deep).active, "deep descendant keeps its own flag");

        // ... yet the deep descendant cannot charge, because `mid` is in its chain
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.SessionInactive.selector, mid), deepPk, deep, merchant, 1, keccak256("gc")
        );
        (bool live, uint16 failing,) = tab.status(deep);
        assertFalse(live);
        assertEq(failing, mid, "status reports the revoked ancestor");
    }

    function testDepthLimit() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(400_000, 1_000_000, 2_000_000, EPOCH, uint64(T0 + 1 days));
        p.allowDelegate = true;

        vm.prank(agent);
        uint16 s2 = tab.openSession(vm.addr(0x1001), root, p, _noPayees());
        vm.prank(vm.addr(0x1001));
        uint16 s3 = tab.openSession(vm.addr(0x1002), s2, p, _noPayees());
        vm.prank(vm.addr(0x1002));
        uint16 s4 = tab.openSession(vm.addr(0x1003), s3, p, _noPayees());
        // a depth-4 session is the deepest chain a charge will be honoured on, so opening a
        // fifth level is refused up front instead of creating a session that can never spend
        vm.expectRevert(SpendTab.DepthExceeded.selector);
        vm.prank(vm.addr(0x1003));
        tab.openSession(vm.addr(0x1004), s4, p, _noPayees());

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
        assertEq(code, 12, "unknown session");
        (code,) = tab.preview(0, merchant, 100_000);
        assertEq(code, 12, "root is not a session");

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
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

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

    function testFactoryRejectsDoubleCreateAndAllowsRelayedCreate() public {
        vm.prank(attacker);
        factory.createTab();

        vm.expectRevert();
        vm.prank(attacker);
        factory.createTab();

        // a relayer may deploy someone's tab for them: the initcode binds the owner
        address predicted = factory.computeTabAddress(otherMerchant);
        vm.prank(attacker);
        address deployed = factory.createTabFor(otherMerchant);
        assertEq(deployed, predicted);
        assertEq(SpendTab(deployed).owner(), otherMerchant);

        vm.expectRevert();
        vm.prank(owner);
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
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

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

    // -----------------------------------------------------------------
    // Audit regressions (2026-11-29 external review)
    // -----------------------------------------------------------------

    /// @notice The signed memo cannot be rewritten by the relayer.
    function testMemoIsPartOfTheSignature() public {
        uint16 id = _openRoot(AGENT_PK, false);
        uint256 deadline = block.timestamp + 300;
        bytes32 orderId = keccak256("memo-order");
        bytes memory sig = _sig(AGENT_PK, id, merchant, 100_000, orderId, deadline);

        vm.expectRevert(SpendTab.BadSignature.selector);
        tab.charge(id, merchant, 100_000, orderId, deadline, keccak256("different memo"), sig);

        tab.charge(id, merchant, 100_000, orderId, deadline, bytes32(0), sig);
        assertEq(token.balanceOf(merchant), 100_000);
    }

    /// @notice The first allowee can be attached atomically when the session is opened.
    function testOpenSessionWithInitialAllowlist() public {
        SpendTab.Policy memory p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 + 7 days));
        vm.prank(owner);
        uint16 id = tab.openSession(agent, 0, p, _onePayee(merchant));

        assertTrue(tab.hasAllowlist(id), "allowlist live from block one");
        assertEq(tab.allowlistCount(id), 1);
        _charge(AGENT_PK, id, merchant, 100_000, keccak256("ok"));
        __chargeRevert(
            abi.encodeWithSelector(SpendTab.PayeeNotAllowed.selector, id, otherMerchant),
            AGENT_PK,
            id,
            otherMerchant,
            100_000,
            keccak256("nope")
        );
    }

    /// @notice Removing the last allowee fails closed: an allowlist never opens by itself, and
    ///         the owner has to clear it deliberately.
    function testRemovingLastPayeeFailsClosed() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.startPrank(owner);
        tab.setPayeeAllowed(id, merchant, true);
        tab.setPayeeAllowed(id, merchant, false);
        vm.stopPrank();

        assertTrue(tab.hasAllowlist(id), "the list stays enforced");
        assertEq(tab.allowlistCount(id), 0);
        (uint8 code,) = tab.preview(id, otherMerchant, 1);
        assertEq(code, 3, "nobody is acceptable while the empty list is enforced");

        vm.prank(owner);
        tab.setAllowlistEnabled(id, false);
        (code,) = tab.preview(id, otherMerchant, 1);
        assertEq(code, 0, "an explicit clear reopens the session");
        _charge(AGENT_PK, id, otherMerchant, 1, keccak256("free-again"));
    }

    /// @notice A session under a revoked ancestor cannot delegate, even if it is still flagged
    ///         active itself (otherwise a revoked key could keep burning session ids).
    function testDescendantOfRevokedChainCannotDelegate() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(200_000, 400_000, 400_000, EPOCH, uint64(T0 + 1 days));
        p.allowDelegate = true;
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

        vm.prank(owner);
        tab.revokeSession(root);

        vm.expectRevert(abi.encodeWithSelector(SpendTab.SessionInactive.selector, root));
        vm.prank(agent2);
        tab.openSession(address(0xF00D), child, p, _noPayees());
    }

    /// @notice The initial allowlist is bounded so one call cannot be arbitrarily expensive.
    function testInitialAllowlistIsBounded() public {
        address[] memory many = new address[](33);
        for (uint256 i = 0; i < many.length; ++i) many[i] = address(uint160(0x5000 + i));
        SpendTab.Policy memory p = _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(T0 + 1 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        vm.prank(owner);
        tab.openSession(agent, 0, p, many);
    }

    /// @notice The explicit toggle can freeze payees and refuses to enable an empty list.
    function testAllowlistToggle() public {
        uint16 id = _openRoot(AGENT_PK, false);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.AllowlistEmpty.selector, id));
        vm.prank(owner);
        tab.setAllowlistEnabled(id, true);

        vm.startPrank(owner);
        tab.setPayeeAllowed(id, merchant, true);
        tab.setAllowlistEnabled(id, false);
        vm.stopPrank();
        assertFalse(tab.hasAllowlist(id));
        (uint8 code,) = tab.preview(id, otherMerchant, 1);
        assertEq(code, 0, "disabled allowlist accepts anyone");

        vm.prank(owner);
        tab.setAllowlistEnabled(id, true);
        (code,) = tab.preview(id, otherMerchant, 1);
        assertEq(code, 3, "re-enabled allowlist refuses a stranger");
    }

    /// @notice preview distinguishes the inputs charge rejects, and sees the tab balance.
    function testPreviewMirrorsChargeForZeroInputsAndBalance() public {
        uint16 id = _openRoot(AGENT_PK, false);

        (uint8 code,) = tab.preview(id, address(0), 100_000);
        assertEq(code, 8, "zero payee");
        (code,) = tab.preview(id, merchant, 0);
        assertEq(code, 9, "zero amount");

        // drain the tab to 0.10 and ask for 0.20: charge would revert InsufficientBalance
        vm.prank(owner);
        tab.withdraw(4_900_000);
        (code,) = tab.preview(id, merchant, 200_000);
        assertEq(code, 10, "tab balance");
        (code,) = tab.preview(id, merchant, 100_000);
        assertEq(code, 0, "what the tab can still cover");
    }

    /// @notice A revoked session reports no budget left, and per-charge never exceeds the
    ///         window, lifetime or balance still available.
    function testRemainingAfterRevocationAndClamping() public {
        uint16 id = _openRoot(AGENT_PK, false);
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("r1"));
        _charge(AGENT_PK, id, merchant, 500_000, keccak256("r2"));

        (uint256 w,, uint256 pc) = tab.remaining(id);
        assertEq(w, WINDOW_CAP - 1_000_000);
        assertEq(pc, 200_000, "per-charge clamped to the window left");

        vm.prank(owner);
        tab.revokeSession(id);
        uint256 t;
        (w, t, pc) = tab.remaining(id);
        assertEq(w, 0);
        assertEq(t, 0);
        assertEq(pc, 0);
    }

    /// @notice A child may not outlive its parent, and the parent key may revoke the child.
    function testChildCannotOutliveParentAndParentCanRevokeChild() public {
        uint16 root = _openRootWithDelegate(AGENT_PK);
        SpendTab.Policy memory p = _policy(100_000, 300_000, 300_000, EPOCH, uint64(T0 + 30 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        vm.prank(agent);
        tab.openSession(agent2, root, p, _noPayees());

        p.expiresAt = uint64(T0 + 1 days);
        vm.prank(agent);
        uint16 child = tab.openSession(agent2, root, p, _noPayees());

        vm.prank(agent);
        tab.revokeSession(child);
        assertFalse(tab.session(child).active);
        // the sibling delegated by the same key is untouched
        assertTrue(tab.session(root).active);
    }

    /// @notice status() is the cheap liveness probe the UI uses.
    function testStatusView() public {
        uint16 id = _openRoot(AGENT_PK, false);
        (bool live, uint16 failing, uint8 code) = tab.status(id);
        assertTrue(live);
        assertEq(failing, 0);
        assertEq(code, 0);

        (live,, code) = tab.status(999);
        assertFalse(live);
        assertEq(code, 12, "unknown session");
    }

    // -----------------------------------------------------------------
    // ERC-1271 contract-wallet session keys
    // -----------------------------------------------------------------

    function testContractWalletKeyCanCharge() public {
        MockERC1271Wallet wallet = new MockERC1271Wallet(agent);
        SpendTab.Policy memory p =
            _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(block.timestamp + 7 days));
        vm.prank(owner);
        uint16 sid = tab.openSession(address(wallet), 0, p, _onePayee(merchant));

        bytes32 orderId = keccak256("contract-wallet-order");
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(sid, merchant, 100_000, orderId, deadline, bytes32(0));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        bytes memory sig = abi.encodePacked(r, s, v);

        uint256 before = token.balanceOf(merchant);
        tab.charge(sid, merchant, 100_000, orderId, deadline, bytes32(0), sig);
        assertEq(token.balanceOf(merchant) - before, 100_000, "a contract wallet key can pay");
        assertEq(tab.session(sid).totalSpent, 100_000);
    }

    function testContractWalletWrongSignerReverts() public {
        MockERC1271Wallet wallet = new MockERC1271Wallet(agent);
        SpendTab.Policy memory p =
            _policy(PER_CHARGE, WINDOW_CAP, TOTAL_CAP, EPOCH, uint64(block.timestamp + 7 days));
        vm.prank(owner);
        uint16 sid = tab.openSession(address(wallet), 0, p, _onePayee(merchant));

        bytes32 orderId = keccak256("contract-wallet-bad");
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(sid, merchant, 100_000, orderId, deadline, bytes32(0));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT2_PK, digest); // not the wallet's signer
        bytes memory sig = abi.encodePacked(r, s, v);

        vm.expectRevert(SpendTab.BadSignature.selector);
        tab.charge(sid, merchant, 100_000, orderId, deadline, bytes32(0), sig);
    }
}
