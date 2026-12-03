// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Test} from "forge-std/Test.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {SpendTab} from "../src/SpendTab.sol";
import {SpendTabFactory} from "../src/SpendTabFactory.sol";
import {PayeeRegistry} from "../src/PayeeRegistry.sol";

contract V3Token is ERC20 {
    constructor() ERC20("Mock USD8", "mUSD8") {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }
}

/// @title Tab402V3Test
/// @notice The v3 surface: an on-chain price list. A payee publishes what it charges for each
///         resource key, the owner can enforce the menu for the whole tab, and from then on a
///         charge settles only if its `memo` is a published resource and its amount is exactly the
///         published price — so the resource, not just the payee and the cap, is part of what the
///         contract verifies. Also `tightenSession`, the owner's brake on a live mandate.
contract Tab402V3Test is Test {
    SpendTab internal tab;
    SpendTabFactory internal factory;
    V3Token internal token;

    uint256 internal constant OWNER_PK = 0xA11CE;
    uint256 internal constant AGENT_PK = 0xB0B;
    uint256 internal constant CHILD_PK = 0x5EED;
    address internal owner = vm.addr(OWNER_PK);
    address internal agent = vm.addr(AGENT_PK);
    address internal merchant = makeAddr("merchant");
    address internal otherPayee = makeAddr("otherPayee");
    address internal facilitator = makeAddr("facilitator");
    address internal stranger = makeAddr("stranger");

    uint128 internal constant PER_CHARGE = 500_000;
    uint128 internal constant WINDOW_CAP = 2_000_000;
    uint128 internal constant TOTAL_CAP = 5_000_000;
    uint32 internal constant EPOCH = 3600;
    uint256 internal constant T0 = 1_800_000_000;

    // The three resources this merchant sells, as the charge's `memo`.
    bytes32 internal constant SIGNAL = keccak256("/api/v1/market-signal");
    bytes32 internal constant SENTIMENT = keccak256("/api/v1/sentiment");
    bytes32 internal constant FORECAST = keccak256("/api/v1/forecast");

    uint128 internal constant SIGNAL_PRICE = 250_000;
    uint128 internal constant SENTIMENT_PRICE = 200_000;

    function setUp() public {
        vm.warp(T0);
        token = new V3Token();
        factory = new SpendTabFactory(token);
        vm.prank(owner);
        tab = SpendTab(factory.createTab());
        token.mint(owner, 1_000e6);
        vm.startPrank(owner);
        token.approve(address(tab), type(uint256).max);
        tab.deposit(10e6);
        vm.stopPrank();
        vm.prank(merchant);
        token.approve(address(tab), type(uint256).max);
    }

    // -- helpers --------------------------------------------------------

    function _policy() internal view returns (SpendTab.Policy memory p) {
        p = SpendTab.Policy({
            perChargeCap: PER_CHARGE,
            windowCap: WINDOW_CAP,
            totalCap: TOTAL_CAP,
            epochLength: EPOCH,
            expiresAt: uint64(block.timestamp + 7 days),
            allowDelegate: true,
            label: keccak256("research-agent")
        });
    }

    function _openRoot() internal returns (uint16 id) {
        address[] memory none = new address[](0);
        vm.prank(owner);
        id = tab.openSession(agent, 0, _policy(), none);
    }

    function _publish(bytes32 resource, uint128 amount) internal {
        vm.prank(merchant);
        tab.setPrice(merchant, resource, amount, true);
    }

    function _enforce(bool on) internal {
        vm.prank(owner);
        tab.setPriceListEnforced(on);
    }

    /// @dev The 402 menu the live deployment publishes: three resources at three prices.
    function _menu() internal {
        _publish(SIGNAL, SIGNAL_PRICE);
        _publish(SENTIMENT, SENTIMENT_PRICE);
        _publish(FORECAST, 350_000);
        _enforce(true);
    }

    function _digest(uint16 sid, address payee, uint128 amount, bytes32 orderId, bytes32 memo)
        internal
        view
        returns (bytes32)
    {
        return tab.chargeDigest(sid, payee, amount, orderId, block.timestamp + 300, memo);
    }

    /// @dev `quote` returns seven values; tests usually want the first two.
    function _code(uint16 sid, address payee, uint128 amount, bytes32 resource)
        internal
        view
        returns (uint8 code, uint16 failing)
    {
        (code, failing,,,,,) = tab.quote(sid, payee, amount, resource);
    }

    function _charge(uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId, bytes32 memo)
        internal
    {
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(sid, payee, amount, orderId, deadline, memo);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(keyPk, digest);
        tab.charge(sid, payee, amount, orderId, deadline, memo, abi.encodePacked(r, s, v));
    }

    // -- publishing -----------------------------------------------------

    function testPayeePublishesItsOwnMenu() public {
        uint128 price = SIGNAL_PRICE;
        uint64 now_ = uint64(block.timestamp);
        vm.expectEmit(true, true, false, true, address(tab));
        emit SpendTab.PriceSet(merchant, SIGNAL, price, true);
        _publish(SIGNAL, price);

        SpendTab.Price memory p = tab.priceOf(merchant, SIGNAL);
        assertEq(p.amount, price);
        assertTrue(p.active);
        assertEq(p.updatedAt, now_);
        assertFalse(tab.priceOf(merchant, SENTIMENT).active, "an unpublished resource is not on the menu");
    }

    function testOnlyThePayeeOrTheOwnerWritesAnEntry() public {
        vm.prank(stranger);
        vm.expectRevert(SpendTab.NotPayeeOrOwner.selector);
        tab.setPrice(merchant, SIGNAL, 1, true);

        // The owner may correct a vendor's entry without holding the vendor's key.
        vm.prank(owner);
        tab.setPrice(merchant, SIGNAL, 7, true);
        assertEq(tab.priceOf(merchant, SIGNAL).amount, 7);
    }

    function testRefusesAZeroPriceOrAZeroResource() public {
        vm.startPrank(merchant);
        vm.expectRevert(SpendTab.ZeroAmount.selector);
        tab.setPrice(merchant, SIGNAL, 0, true);
        vm.expectRevert(SpendTab.ZeroAddress.selector);
        tab.setPrice(merchant, bytes32(0), 1, true);
        vm.expectRevert(SpendTab.ZeroAddress.selector);
        tab.setPrice(address(0), SIGNAL, 1, true);
        // Withdrawing an entry needs no price, so a zero amount is fine there.
        tab.setPrice(merchant, SIGNAL, 1, true);
        tab.setPrice(merchant, SIGNAL, 0, false);
        assertFalse(tab.priceOf(merchant, SIGNAL).active);
        vm.stopPrank();
    }

    function testEnforcementToggleIsOwnerOnly() public {
        vm.prank(stranger);
        vm.expectRevert(SpendTab.NotOwner.selector);
        tab.setPriceListEnforced(true);

        vm.expectEmit(false, false, false, true, address(tab));
        emit SpendTab.PriceListEnforced(true);
        _enforce(true);
        assertTrue(tab.priceListEnforced());
    }

    // -- settling at the published price --------------------------------

    function testChargeAtThePublishedPriceSettles() public {
        uint16 root = _openRoot();
        _menu();

        _charge(AGENT_PK, root, merchant, SIGNAL_PRICE, keccak256("order-1"), SIGNAL);

        assertEq(token.balanceOf(merchant), SIGNAL_PRICE);
        SpendTab.Receipt memory r = tab.receiptOf(root, keccak256("order-1"));
        assertEq(r.amount, SIGNAL_PRICE);
        assertEq(r.payee, merchant);
    }

    function testChargeAboveThePublishedPriceIsRefused() public {
        uint16 root = _openRoot();
        _menu();

        uint128 offered = SIGNAL_PRICE + 1;
        uint256 deadline = block.timestamp + 300;
        bytes32 order = keccak256("overpay");
        bytes32 digest = tab.chargeDigest(root, merchant, offered, order, deadline, SIGNAL);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);

        vm.expectRevert(
            abi.encodeWithSelector(SpendTab.PriceMismatch.selector, merchant, SIGNAL, offered, SIGNAL_PRICE)
        );
        tab.charge(root, merchant, offered, order, deadline, SIGNAL, abi.encodePacked(r, s, v));

        assertEq(token.balanceOf(merchant), 0, "nothing moved");
        (, uint256 totalLeft,) = tab.remaining(root);
        assertEq(totalLeft, TOTAL_CAP, "the refused charge spent no budget");
    }

    function testChargeBelowThePublishedPriceIsRefusedToo() public {
        uint16 root = _openRoot();
        _menu();
        uint128 cheap = SIGNAL_PRICE - 1;
        bytes32 order = keccak256("underpay");
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(root, merchant, cheap, order, deadline, SIGNAL);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        vm.expectRevert(
            abi.encodeWithSelector(SpendTab.PriceMismatch.selector, merchant, SIGNAL, cheap, SIGNAL_PRICE)
        );
        tab.charge(root, merchant, cheap, order, deadline, SIGNAL, abi.encodePacked(r, s, v));
    }

    function testChargeForAnUnpublishedResourceIsRefused() public {
        uint16 root = _openRoot();
        _publish(SIGNAL, SIGNAL_PRICE);
        _enforce(true);

        bytes32 order = keccak256("unpriced");
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(root, merchant, SIGNAL_PRICE, order, deadline, FORECAST);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        vm.expectRevert(
            abi.encodeWithSelector(SpendTab.ResourceNotPriced.selector, merchant, FORECAST)
        );
        tab.charge(root, merchant, SIGNAL_PRICE, order, deadline, FORECAST, abi.encodePacked(r, s, v));
    }

    function testAWithdrawnEntryClosesTheResource() public {
        uint16 root = _openRoot();
        _menu();
        _charge(AGENT_PK, root, merchant, SIGNAL_PRICE, keccak256("before"), SIGNAL);

        vm.prank(merchant);
        tab.setPrice(merchant, SIGNAL, SIGNAL_PRICE, false);

        (uint8 code,) = _code(root, merchant, SIGNAL_PRICE, SIGNAL);
        assertEq(code, 13, "quote agrees with charge: resource not priced");

        bytes32 order = keccak256("after");
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(root, merchant, SIGNAL_PRICE, order, deadline, SIGNAL);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.ResourceNotPriced.selector, merchant, SIGNAL));
        tab.charge(root, merchant, SIGNAL_PRICE, order, deadline, SIGNAL, abi.encodePacked(r, s, v));
    }

    function testRepricingAppliesToTheNextChargeImmediately() public {
        uint16 root = _openRoot();
        _menu();

        vm.prank(merchant);
        tab.setPrice(merchant, SIGNAL, 300_000, true);

        (uint8 stale,) = _code(root, merchant, SIGNAL_PRICE, SIGNAL);
        assertEq(stale, 14, "the old price is now a mismatch");
        (uint8 fresh,) = _code(root, merchant, 300_000, SIGNAL);
        assertEq(fresh, 0);

        _charge(AGENT_PK, root, merchant, 300_000, keccak256("new-price"), SIGNAL);
        assertEq(token.balanceOf(merchant), 300_000);
    }

    function testWithEnforcementOffTheTabAcceptsAnyAmount() public {
        uint16 root = _openRoot();
        _publish(SIGNAL, SIGNAL_PRICE); // published, but not enforced
        assertFalse(tab.priceListEnforced());

        _charge(AGENT_PK, root, merchant, SIGNAL_PRICE + 40_000, keccak256("free-for-all"), SIGNAL);
        assertEq(token.balanceOf(merchant), SIGNAL_PRICE + 40_000);
    }

    function testTheMenuIsPerPayeeNotGlobal() public {
        uint16 root = _openRoot();
        // Two vendors sell the same resource key at different prices (a competing venue).
        _publish(SIGNAL, SIGNAL_PRICE);
        vm.prank(otherPayee);
        tab.setPrice(otherPayee, SIGNAL, 100_000, true);
        _enforce(true);

        _charge(AGENT_PK, root, merchant, SIGNAL_PRICE, keccak256("venue-a"), SIGNAL);
        _charge(AGENT_PK, root, otherPayee, 100_000, keccak256("venue-b"), SIGNAL);

        assertEq(token.balanceOf(merchant), SIGNAL_PRICE);
        assertEq(token.balanceOf(otherPayee), 100_000);
    }

    function testPaymentCannotBeMovedToAnotherResourceAtTheSamePrice() public {
        uint16 root = _openRoot();
        _publish(SIGNAL, 250_000);
        _publish(SENTIMENT, 250_000); // same price, different resource
        _enforce(true);

        bytes32 order = keccak256("bound");
        uint256 deadline = block.timestamp + 300;
        // The agent signed for SIGNAL; a relayer that swaps the memo gets a bad signature, because
        // the memo is inside the signed struct.
        bytes32 digest = tab.chargeDigest(root, merchant, 250_000, order, deadline, SIGNAL);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        vm.expectRevert(SpendTab.BadSignature.selector);
        tab.charge(root, merchant, 250_000, order, deadline, SENTIMENT, abi.encodePacked(r, s, v));
    }

    // -- the quote behind the UI ----------------------------------------

    function testQuoteReportsThePublishedPriceAndTheSplit() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator);
        _menu();

        (uint8 code,, uint256 gross, uint256 fee, uint256 net, uint128 published, bool enforced) =
            tab.quote(root, merchant, SIGNAL_PRICE, SIGNAL);
        assertEq(code, 0);
        assertEq(gross, SIGNAL_PRICE);
        assertEq(fee, 7_500);
        assertEq(net, 242_500);
        assertEq(published, SIGNAL_PRICE);
        assertTrue(enforced);

        // A quote for an amount the menu does not publish answers 14 but still says what the
        // published price is, so a client can show the difference instead of "reverted".
        (uint8 bad,,, , , uint128 pub2,) = tab.quote(root, merchant, 1, SIGNAL);
        assertEq(bad, 14);
        assertEq(pub2, SIGNAL_PRICE);
    }

    function testPreviewAndChargeNameTheSameRefusalForPrice() public {
        uint16 root = _openRoot();
        _publish(SIGNAL, SIGNAL_PRICE);
        _enforce(true);

        // preview() with no resource named cannot pass the price gate, and says so with code 13.
        (uint8 viaPreview,) = tab.preview(root, merchant, SIGNAL_PRICE);
        assertEq(viaPreview, 13);
        (uint8 viaQuote,) = _code(root, merchant, SIGNAL_PRICE, SENTIMENT);
        assertEq(viaQuote, 13);
        (uint8 mismatch,) = _code(root, merchant, SIGNAL_PRICE + 1, SIGNAL);
        assertEq(mismatch, 14);
        (uint8 ok,) = _code(root, merchant, SIGNAL_PRICE, SIGNAL);
        assertEq(ok, 0);
    }

    function testFuzzOnlyThePublishedPriceSettles(uint128 offered) public {
        uint16 root = _openRoot();
        _publish(SIGNAL, SIGNAL_PRICE);
        _enforce(true);
        offered = uint128(bound(offered, 1, PER_CHARGE)); // 0 is a different refusal (ZeroAmount)

        uint256 deadline = block.timestamp + 300;
        bytes32 order = keccak256(abi.encode("fuzz", offered));
        bytes32 digest = tab.chargeDigest(root, merchant, offered, order, deadline, SIGNAL);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);

        if (offered == SIGNAL_PRICE) {
            tab.charge(root, merchant, offered, order, deadline, SIGNAL, abi.encodePacked(r, s, v));
            assertEq(token.balanceOf(merchant), SIGNAL_PRICE);
        } else {
            vm.expectRevert(
                abi.encodeWithSelector(SpendTab.PriceMismatch.selector, merchant, SIGNAL, offered, SIGNAL_PRICE)
            );
            tab.charge(root, merchant, offered, order, deadline, SIGNAL, abi.encodePacked(r, s, v));
            assertEq(token.balanceOf(merchant), 0);
        }
    }

    // -- tightening a live mandate --------------------------------------

    function testTightenSessionNarrowsLiveCaps() public {
        uint16 root = _openRoot();
        _charge(AGENT_PK, root, merchant, 100_000, keccak256("before-tighten"), bytes32(0));

        vm.prank(owner);
        tab.tightenSession(root, 50_000, 150_000, 150_000, uint64(block.timestamp + 2 days));

        SpendTab.Session memory sess = tab.session(root);
        assertEq(sess.perChargeCap, 50_000);
        assertEq(sess.windowCap, 150_000);
        assertEq(sess.totalSpent, 100_000, "the receipt history is untouched");

        (uint8 code,) = _code(root, merchant, 60_000, bytes32(0));
        assertEq(code, 4, "above the narrowed per-charge cap");

        uint256 deadline = block.timestamp + 300;
        bytes32 order = keccak256("too-big-now");
        bytes32 digest = tab.chargeDigest(root, merchant, 60_000, order, deadline, bytes32(0));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.PerChargeCapExceeded.selector, root, 60_000, 50_000));
        tab.charge(root, merchant, 60_000, order, deadline, bytes32(0), abi.encodePacked(r, s, v));
    }

    function testTightenCanOnlyNarrow() public {
        uint16 root = _openRoot();
        vm.startPrank(owner);
        vm.expectRevert(SpendTab.NotTightening.selector);
        tab.tightenSession(root, PER_CHARGE + 1, WINDOW_CAP, TOTAL_CAP, uint64(block.timestamp + 7 days));
        vm.expectRevert(SpendTab.NotTightening.selector);
        tab.tightenSession(root, PER_CHARGE, WINDOW_CAP, TOTAL_CAP, uint64(block.timestamp + 8 days));
        vm.expectRevert(SpendTab.InvalidPolicy.selector);
        tab.tightenSession(root, 0, WINDOW_CAP, TOTAL_CAP, uint64(block.timestamp + 1 days));
        vm.expectRevert(SpendTab.ExpiryInPast.selector);
        tab.tightenSession(root, PER_CHARGE, WINDOW_CAP, TOTAL_CAP, uint64(block.timestamp - 1));
        vm.stopPrank();

        vm.prank(stranger);
        vm.expectRevert(SpendTab.NotOwner.selector);
        tab.tightenSession(root, 1, 1, 1, uint64(block.timestamp + 1 hours));

        vm.prank(owner);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.UnknownSession.selector, 77));
        tab.tightenSession(77, 1, 1, 1, uint64(block.timestamp + 1 hours));
    }

    function testTightenedExpiryStopsADescendantToo() public {
        uint16 root = _openRoot();
        address[] memory none = new address[](0);
        SpendTab.Policy memory childPolicy = _policy();
        childPolicy.perChargeCap = 100_000;
        childPolicy.windowCap = 100_000;
        childPolicy.totalCap = 100_000;
        vm.prank(agent);
        uint16 child = tab.openSession(vm.addr(CHILD_PK), root, childPolicy, none);

        vm.prank(owner);
        tab.tightenSession(root, PER_CHARGE, WINDOW_CAP, TOTAL_CAP, uint64(block.timestamp + 10));

        vm.warp(block.timestamp + 11);
        (uint8 code, uint16 failing) = _code(child, merchant, 10_000, bytes32(0));
        assertEq(code, 2, "expired");
        assertEq(failing, root, "the refusal names the ancestor whose expiry was cut");
    }
}
