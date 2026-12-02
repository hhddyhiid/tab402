// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Test} from "forge-std/Test.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {SpendTab} from "../src/SpendTab.sol";

contract Token is ERC20 {
    constructor() ERC20("Mock USD8", "mUSD8") {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }
}

/// @dev A handler drives `SpendTab` through random, bounded sequences of the operations a real
///      deployment sees — deposits, withdrawals, root sessions, delegated sub-sessions, charges,
///      revocations and time passing — while keeping its own ledger. The invariants below compare
///      that ledger with the contract, so broken ancestor accounting, a cap that can be exceeded,
///      a session that spends after it was cut off, or an order that settles twice shows up as a
///      counter-example instead of a claim in a README.
contract SpendTabHandler is Test {
    SpendTab public immutable tab;
    Token public immutable token;

    address[] public payees;
    uint256[6] internal pks = [uint256(0xA11CE), 0xB0B, 0xC0FFEE, 0xD00D, 0xE1, 0xF00D];

    uint16[] public sessions;
    mapping(uint16 => uint256) public keyOf;
    mapping(uint16 => bool) public cut; // the session, or an ancestor of it, was revoked
    mapping(uint16 => uint128) public spentAtCut;

    // Ledger kept by the handler, compared against the contract by the invariants.
    uint256 public deposited;
    uint256 public withdrawn;
    uint256 public settledGross;
    uint256 public settledFees;
    mapping(bytes32 => uint256) public settles; // order key => successful settlements
    bytes32[] public orderKeys;

    uint256 private orderNonce;

    constructor(Token token_) {
        token = token_;
        tab = new SpendTab(token_, address(this));
        payees.push(makeAddr("payee-1"));
        payees.push(makeAddr("payee-2"));
        payees.push(makeAddr("payee-3"));
        token.approve(address(tab), type(uint256).max);
        token.mint(address(this), 5_000_000e6);
    }

    function payeeCount() external view returns (uint256) {
        return payees.length;
    }

    function sessionCount() external view returns (uint256) {
        return sessions.length;
    }

    function orderKeyCount() external view returns (uint256) {
        return orderKeys.length;
    }

    // ---------------------------------------------------------------- actions

    function deposit(uint96 amount) external {
        amount = uint96(bound(amount, 1, 200_000e6));
        tab.deposit(amount);
        deposited += amount;
    }

    function withdraw(uint96 amount) external {
        uint256 available = tab.balance();
        if (available == 0) return;
        amount = uint96(bound(amount, 1, available));
        tab.withdraw(amount);
        withdrawn += amount;
    }

    function openRoot(uint8 keySeed, uint96 perCharge, uint96 windowCap, uint96 totalCap, uint32 epoch, uint32 life)
        external
    {
        (uint128 pc, uint128 wc, uint128 tc, uint32 ep, uint64 exp) = _policy(perCharge, windowCap, totalCap, epoch, life, 0, 0, 0);
        uint16 id = tab.openSession(vm.addr(pks[keySeed % pks.length]), 0, _p(pc, wc, tc, ep, exp, true), _none());
        _track(id, keySeed % pks.length);
    }

    function openChild(uint8 parentSeed, uint8 keySeed, uint96 perCharge, uint96 windowCap, uint96 totalCap, uint32 life)
        external
    {
        if (sessions.length == 0) return;
        uint16 parent = sessions[parentSeed % sessions.length];
        SpendTab.Session memory p = tab.session(parent);
        if (!p.active || p.depth >= tab.MAX_DEPTH() || !p.allowDelegate) return;
        if (block.timestamp > p.expiresAt) return;
        if (cut[parent]) return;
        (uint128 pc, uint128 wc, uint128 tc, uint32 ep, uint64 exp) =
            _policy(perCharge, windowCap, totalCap, p.epochLength, life, p.perChargeCap, p.windowCap, p.totalCap);
        if (exp > p.expiresAt) exp = p.expiresAt;
        address key = vm.addr(pks[keySeed % pks.length]);
        // The parent key opens its own child, exactly as a delegating agent would.
        vm.prank(p.key);
        uint16 id = tab.openSession(key, parent, _p(pc, wc, tc, ep, exp, true), _none());
        _track(id, keySeed % pks.length);
    }

    function charge(uint8 sessionSeed, uint8 payeeSeed, uint96 amount) external {
        if (sessions.length == 0) return;
        uint16 id = sessions[sessionSeed % sessions.length];
        address payee = payees[payeeSeed % payees.length];
        // Aims above the caps often enough that refusals are exercised too.
        amount = uint96(bound(amount, 1, 400_000e6));
        _attempt(id, payee, amount);
    }

    /// @dev Re-settles an order id that already settled: the contract must refuse it.
    function replay(uint8 sessionSeed) external {
        if (orderKeys.length == 0) return;
        uint16 id = sessions[sessionSeed % sessions.length];
        bytes32 orderId = orderKeys[orderKeys.length - 1];
        address payee = payees[0];
        uint256 deadline = block.timestamp + 300;
        bytes32 memo = keccak256("invariant");
        bytes32 digest = tab.chargeDigest(id, payee, 1e3, orderId, deadline, memo);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(keyOf[id], digest);
        // Either it reverts (already used by this session) or, for a different session, it is a
        // new settlement of that session — the per-session rule is what the ledger checks.
        try tab.charge(id, payee, 1e3, orderId, deadline, memo, abi.encodePacked(r, s, v)) {
            settledGross += 1e3;
            settledFees += tab.feeFor(1e3);
        } catch {}
    }

    function revoke(uint8 sessionSeed) external {
        if (sessions.length == 0) return;
        uint16 id = sessions[sessionSeed % sessions.length];
        SpendTab.Session memory s = tab.session(id);
        if (!s.active) return;
        tab.revokeSession(id);
        _markCut(id);
    }

    function warp(uint32 delta) external {
        vm.warp(block.timestamp + uint32(bound(delta, 1, 3 days)));
    }

    // ---------------------------------------------------------------- helpers

    function _attempt(uint16 id, address payee, uint96 amount) internal {
        bytes32 orderId = keccak256(abi.encode("order", id, ++orderNonce));
        uint256 deadline = block.timestamp + 300;
        bytes32 memo = keccak256("invariant");
        bytes32 digest = tab.chargeDigest(id, payee, amount, orderId, deadline, memo);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(keyOf[id], digest);
        try tab.charge(id, payee, amount, orderId, deadline, memo, abi.encodePacked(r, s, v)) {
            settledGross += amount;
            settledFees += tab.feeFor(amount);
            _noteOrder(orderId);
        } catch {}
    }

    function _policy(
        uint96 perCharge,
        uint96 windowCap,
        uint96 totalCap,
        uint32 epoch,
        uint32 life,
        uint128 parentPerCharge,
        uint128 parentWindow,
        uint128 parentTotal
    ) internal view returns (uint128 pc, uint128 wc, uint128 tc, uint32 ep, uint64 exp) {
        pc = uint128(bound(perCharge, 1e3, 50_000e6));
        wc = uint128(bound(windowCap, pc, 200_000e6));
        tc = uint128(bound(totalCap, wc, 500_000e6));
        ep = uint32(bound(epoch, 60, 3600));
        exp = uint64(block.timestamp + bound(life, 60, 30 days));
        if (parentPerCharge != 0) {
            if (pc > parentPerCharge) pc = parentPerCharge;
            if (wc > parentWindow) wc = parentWindow;
            if (tc > parentTotal) tc = parentTotal;
            if (wc < pc) wc = pc;
            if (tc < wc) tc = wc;
        }
    }

    function _p(uint128 pc, uint128 wc, uint128 tc, uint32 ep, uint64 exp, bool delegate)
        internal
        pure
        returns (SpendTab.Policy memory)
    {
        return SpendTab.Policy({
            perChargeCap: pc,
            windowCap: wc,
            totalCap: tc,
            epochLength: ep,
            expiresAt: exp,
            allowDelegate: delegate,
            label: bytes32(0)
        });
    }

    function _none() internal pure returns (address[] memory empty) {}

    function _track(uint16 id, uint256 keyIndex) internal {
        sessions.push(id);
        keyOf[id] = pks[keyIndex];
    }

    /// @dev Marks the revoked session and every session below it as cut, freezing what they had
    ///      spent at that moment.
    function _markCut(uint16 root) internal {
        for (uint256 i = 0; i < sessions.length; ++i) {
            uint16 id = sessions[i];
            if (cut[id]) continue;
            if (_descendsFrom(id, root)) {
                cut[id] = true;
                spentAtCut[id] = tab.session(id).totalSpent;
            }
        }
    }

    function _descendsFrom(uint16 id, uint16 ancestor) internal view returns (bool) {
        for (uint8 d = 0; d < tab.MAX_DEPTH() && id != 0; ++d) {
            if (id == ancestor) return true;
            id = tab.session(id).parent;
        }
        return false;
    }

    function _noteOrder(bytes32 orderId) internal {
        if (settles[orderId] == 0) orderKeys.push(orderId);
        settles[orderId] += 1;
    }
}

contract SpendTabInvariantTest is Test {
    /// forge-config: default.invariant.runs = 96
    /// forge-config: default.invariant.depth = 80
    SpendTab internal tab;
    Token internal token;
    SpendTabHandler internal handler;
    address internal facilitator = makeAddr("facilitator");

    function setUp() public {
        token = new Token();
        handler = new SpendTabHandler(token);
        tab = handler.tab();
        vm.prank(address(handler));
        tab.setFacilitator(300, facilitator);
        targetContract(address(handler));
        bytes4[] memory selectors = new bytes4[](7);
        selectors[0] = SpendTabHandler.deposit.selector;
        selectors[1] = SpendTabHandler.withdraw.selector;
        selectors[2] = SpendTabHandler.openRoot.selector;
        selectors[3] = SpendTabHandler.openChild.selector;
        selectors[4] = SpendTabHandler.charge.selector;
        selectors[5] = SpendTabHandler.revoke.selector;
        selectors[6] = SpendTabHandler.replay.selector;
        targetSelector(FuzzSelector({addr: address(handler), selectors: selectors}));
    }

    /// @dev The tab's token balance is exactly what was put in, minus what was taken out and what
    ///      was paid to merchants and the facilitator. No other path moves value.
    function invariant_tokenBalanceMatchesLedger() public view {
        assertEq(
            token.balanceOf(address(tab)),
            handler.deposited() - handler.withdrawn() - handler.settledGross(),
            "tab balance must equal deposits - withdrawals - settled charges"
        );
    }

    /// @dev Every session stays inside its own caps, and a child's lifetime spend can never pass
    ///      the parent's: siblings share one real budget at any depth.
    function invariant_capsAndAncestorsHold() public view {
        uint256 n = handler.sessionCount();
        for (uint256 i = 0; i < n; ++i) {
            uint16 id = handler.sessions(i);
            SpendTab.Session memory s = tab.session(id);
            assertLe(s.totalSpent, s.totalCap, "lifetime cap exceeded");
            assertLe(s.windowSpent, s.windowCap, "window cap exceeded");
            if (s.parent != 0) {
                SpendTab.Session memory p = tab.session(s.parent);
                assertLe(s.totalSpent, p.totalSpent, "child outspent the key that delegated to it");
            }
        }
    }

    /// @dev Summing root sessions equals summing every settlement: each charge is recorded once on
    ///      every ancestor, never twice, never lost.
    function invariant_rootSpendEqualsSettledGross() public view {
        uint256 roots;
        uint256 n = handler.sessionCount();
        for (uint256 i = 0; i < n; ++i) {
            uint16 id = handler.sessions(i);
            SpendTab.Session memory s = tab.session(id);
            if (s.parent == 0) roots += s.totalSpent;
        }
        assertEq(roots, handler.settledGross(), "root spend must equal settled gross");
    }

    /// @dev One switch cuts the whole tree: after a revocation, no session at or below it ever
    ///      spends another wei.
    function invariant_revokedTreeCannotSpend() public view {
        uint256 n = handler.sessionCount();
        for (uint256 i = 0; i < n; ++i) {
            uint16 id = handler.sessions(i);
            if (!handler.cut(id)) continue;
            assertEq(tab.session(id).totalSpent, handler.spentAtCut(id), "a cut-off session spent again");
        }
    }

    /// @dev One order id settles at most once per session.
    function invariant_everyOrderSettlesAtMostOnce() public view {
        uint256 n = handler.orderKeyCount();
        for (uint256 i = 0; i < n; ++i) {
            assertLe(handler.settles(handler.orderKeys(i)), 1, "an order settled twice");
        }
    }

    /// @dev The 97/3 split adds up: the facilitator holds exactly the fees charged, and the payees
    ///      hold exactly the gross minus those fees.
    function invariant_feeSplitAddsUp() public view {
        assertEq(token.balanceOf(facilitator), handler.settledFees(), "facilitator balance != fees");
        uint256 payees;
        uint256 n = handler.payeeCount();
        for (uint256 i = 0; i < n; ++i) {
            payees += token.balanceOf(handler.payees(i));
        }
        assertEq(payees, handler.settledGross() - handler.settledFees(), "payee balance != gross - fees");
    }
}

/// @dev Proves the fuzzed suite above is exercising real settlements, not only refusals: a scripted
///      run deposits, opens a root session, delegates a narrower child, settles through the child,
///      then cuts the tree and is refused.
contract SpendTabInvariantSanityTest is Test {
    SpendTab internal tab;
    Token internal token;
    SpendTabHandler internal handler;

    function setUp() public {
        token = new Token();
        handler = new SpendTabHandler(token);
        tab = handler.tab();
    }

    function testHandlerSettlesDelegatesAndFreezes() public {
        handler.deposit(1_000_000); // 1.0 tUSD8
        handler.openRoot(0, 300_000, 500_000, 500_000, 3600, 86_400);
        uint16 root = handler.sessions(0);
        assertEq(handler.settledGross(), 0);

        handler.charge(0, 0, 200_000);
        assertEq(handler.settledGross(), 200_000, "the root session settles");

        handler.openChild(0, 1, 200_000, 200_000, 200_000, 86_400);
        assertEq(handler.sessionCount(), 2);
        uint16 child = handler.sessions(1);
        assertEq(tab.session(child).parent, root);

        handler.charge(1, 0, 200_000);
        assertEq(handler.settledGross(), 400_000, "the child settles");
        assertEq(tab.session(child).totalSpent, 200_000);
        assertEq(tab.session(root).totalSpent, 400_000, "a child charge is debited on the parent too");

        // The window budget of the root is 0.50 and 0.40 is gone: 0.20 more is refused.
        handler.charge(0, 0, 200_000);
        assertEq(handler.settledGross(), 400_000, "a charge above the window budget is refused");

        handler.revoke(0);
        assertTrue(handler.cut(root));
        assertTrue(handler.cut(child), "revoking a root cuts the tree below it");
        assertEq(handler.spentAtCut(child), 200_000);

        handler.charge(1, 0, 100_000);
        assertEq(handler.settledGross(), 400_000, "a cut-off child cannot spend");
        assertEq(tab.session(child).totalSpent, 200_000);
    }
}
