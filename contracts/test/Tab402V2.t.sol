// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {Test} from "forge-std/Test.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {SpendTab} from "../src/SpendTab.sol";
import {SpendTabFactory} from "../src/SpendTabFactory.sol";
import {PayeeRegistry} from "../src/PayeeRegistry.sol";
import {ERC8004IdentityAdapter, IERC8004IdentityRegistry} from "../src/ERC8004IdentityAdapter.sol";

contract MockToken is ERC20 {
    constructor() ERC20("Mock USD8", "mUSD8") {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }
}

/// @dev The two reads of an ERC-8004 identity registry that the adapter uses, with settable
///      answers so a wallet rotation, a burned identity and a reverting registry can be tested.
contract MockERC8004Registry {
    mapping(uint256 agentId => address identityOwner) public ownerOf;
    mapping(uint256 agentId => address wallet) public getAgentWallet;
    bool public revertWallet;

    function setAgent(uint256 agentId, address identityOwner, address wallet) external {
        ownerOf[agentId] = identityOwner;
        getAgentWallet[agentId] = wallet;
    }

    function burn(uint256 agentId) external {
        ownerOf[agentId] = address(0);
        getAgentWallet[agentId] = address(0);
    }

    function setRevertWallet(bool on) external {
        revertWallet = on;
    }

    function walletOf(uint256 agentId) external view returns (address) {
        if (revertWallet) revert("registry down");
        return getAgentWallet[agentId];
    }
}

contract Tab402V2Test is Test {
    SpendTab internal tab;
    SpendTabFactory internal factory;
    MockToken internal token;

    uint256 internal constant OWNER_PK = 0xA11CE;
    uint256 internal constant AGENT_PK = 0xB0B;
    address internal owner = vm.addr(OWNER_PK);
    address internal agent = vm.addr(AGENT_PK);
    address internal merchant = makeAddr("merchant");
    address internal facilitator = makeAddr("facilitator");
    address internal stranger = makeAddr("stranger");

    uint128 internal constant PER_CHARGE = 500_000;
    uint128 internal constant WINDOW_CAP = 1_200_000;
    uint128 internal constant TOTAL_CAP = 2_000_000;
    uint32 internal constant EPOCH = 3600;
    uint256 internal constant T0 = 1_800_000_000;

    function setUp() public {
        vm.warp(T0);
        token = new MockToken();
        factory = new SpendTabFactory(token);
        vm.prank(owner);
        tab = SpendTab(factory.createTab());
        token.mint(owner, 1_000e6);
        vm.startPrank(owner);
        token.approve(address(tab), type(uint256).max);
        tab.deposit(5e6);
        vm.stopPrank();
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
            label: keccak256("payee-agent")
        });
    }

    function _openRoot() internal returns (uint16 id) {
        address[] memory none = new address[](0);
        vm.prank(owner);
        id = tab.openSession(agent, 0, _policy(), none);
    }

    function _charge(uint256 keyPk, uint16 sid, address payee, uint128 amount, bytes32 orderId) internal {
        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(sid, payee, amount, orderId, deadline, bytes32(0));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(keyPk, digest);
        tab.charge(sid, payee, amount, orderId, deadline, bytes32(0), abi.encodePacked(r, s, v));
    }

    // -- fee split ------------------------------------------------------

    function testFeeSplitPaysMerchantAndFacilitator() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator); // 3%

        _charge(AGENT_PK, root, merchant, 100_000, keccak256("order-1"));

        assertEq(token.balanceOf(merchant), 97_000, "merchant receives 97%");
        assertEq(token.balanceOf(facilitator), 3_000, "facilitator receives 3%");
        assertEq(tab.feeBps(), 300);
        assertEq(tab.facilitator(), facilitator);
    }

    function testFeeIsCountedGrossAgainstEveryBudget() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator);

        _charge(AGENT_PK, root, merchant, 100_000, keccak256("gross"));

        (, uint256 totalLeft,) = tab.remaining(root);
        assertEq(totalLeft, TOTAL_CAP - 100_000, "the fee cannot hide spend from the cap");
        SpendTab.Session memory s = tab.session(root);
        assertEq(s.totalSpent, 100_000);
    }

    function testFeeIsChargedOnceForADelegatedCharge() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator);

        SpendTab.Policy memory child = _policy();
        child.perChargeCap = 100_000;
        child.windowCap = 100_000;
        child.totalCap = 100_000;
        address[] memory none = new address[](0);
        address childKey = vm.addr(0x5EED);
        vm.prank(agent);
        uint16 childId = tab.openSession(childKey, root, child, none);

        _charge(0x5EED, childId, merchant, 100_000, keccak256("child"));

        assertEq(token.balanceOf(merchant), 97_000);
        assertEq(token.balanceOf(facilitator), 3_000, "one fee per settled charge, not per level");
    }

    function testFeeCanBeTurnedOffAndIsCapped() public {
        vm.startPrank(owner);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.FeeTooHigh.selector, 501));
        tab.setFacilitator(501, facilitator);

        vm.expectRevert(SpendTab.ZeroAddress.selector);
        tab.setFacilitator(300, address(0));

        tab.setFacilitator(500, facilitator);
        assertEq(tab.feeFor(100_000), 5_000, "5% is the ceiling");

        tab.setFacilitator(0, address(0));
        assertEq(tab.feeFor(100_000), 0, "0 bps means settlement is free");
        vm.stopPrank();
    }

    function testFeeChangeIsOwnerOnly() public {
        vm.prank(stranger);
        vm.expectRevert(SpendTab.NotOwner.selector);
        tab.setFacilitator(300, facilitator);
    }

    function testFuzzFeeNeverExceedsAmount(uint96 raw, uint16 bps) public {
        bps = uint16(bound(bps, 0, 500));
        vm.prank(owner);
        tab.setFacilitator(bps, facilitator);

        uint256 amount = bound(raw, 1, 1_000_000);
        uint256 fee = tab.feeFor(amount);
        assertLe(fee, amount, "the tab can never charge more than the payment");
        assertEq(amount - fee + fee, amount);
    }

    // -- on-chain receipts ----------------------------------------------

    function testReceiptIsWrittenOnChain() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator);
        bytes32 orderId = keccak256("receipt-order");

        _charge(AGENT_PK, root, merchant, 250_000, orderId);

        SpendTab.Receipt memory r = tab.receiptOf(root, orderId);
        assertEq(r.payee, merchant);
        assertEq(r.signer, agent);
        assertEq(r.amount, 250_000);
        assertEq(r.fee, 7_500);
        assertEq(r.settledAt, block.timestamp);
    }

    function testReceiptOfUnknownOrderIsEmpty() public {
        uint16 root = _openRoot();
        SpendTab.Receipt memory r = tab.receiptOf(root, keccak256("never"));
        assertEq(r.payee, address(0));
        assertEq(r.amount, 0);
    }

    function testPreviewChargeQuotesGrossFeeAndNet() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator);

        (uint8 code,, uint256 gross, uint256 fee, uint256 net) = tab.previewCharge(root, merchant, 100_000);
        assertEq(code, 0);
        assertEq(gross, 100_000);
        assertEq(fee, 3_000);
        assertEq(net, 97_000);
    }

    function testPreviewChargeReportsRefusalWithoutAFee() public {
        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setFacilitator(300, facilitator);

        (uint8 code,, uint256 gross, uint256 fee, uint256 net) = tab.previewCharge(root, merchant, PER_CHARGE + 1);
        assertEq(code, 4, "per-charge cap");
        assertEq(gross, PER_CHARGE + 1);
        assertEq(fee, 0);
        assertEq(net, PER_CHARGE + 1);
    }

    // -- payee registry gate -------------------------------------------

    function testSetPayeeRegistryRejectsAnEOA() public {
        vm.prank(owner);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.RegistryNotContract.selector, stranger));
        tab.setPayeeRegistry(stranger);
    }

    function testRegistryGateRefusesUnregisteredPayee() public {
        PayeeRegistry registry = new PayeeRegistry(owner);
        vm.prank(owner);
        registry.setPayee(merchant, true, keccak256("merchant-profile"));

        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setPayeeRegistry(address(registry));

        _charge(AGENT_PK, root, merchant, 100_000, keccak256("registered"));

        (uint8 code,) = tab.preview(root, stranger, 100_000);
        assertEq(code, 11, "not registered");

        uint256 deadline = block.timestamp + 300;
        bytes32 digest = tab.chargeDigest(root, stranger, 100_000, keccak256("unregistered"), deadline, bytes32(0));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(AGENT_PK, digest);
        vm.expectRevert(abi.encodeWithSelector(SpendTab.PayeeNotRegistered.selector, stranger));
        tab.charge(root, stranger, 100_000, keccak256("unregistered"), deadline, bytes32(0), abi.encodePacked(r, s, v));
    }

    function testRegistryIsOwnerOnlyAndCanBeCleared() public {
        PayeeRegistry registry = new PayeeRegistry(owner);
        vm.prank(stranger);
        vm.expectRevert(SpendTab.NotOwner.selector);
        tab.setPayeeRegistry(address(registry));

        uint16 root = _openRoot();
        vm.startPrank(owner);
        tab.setPayeeRegistry(address(registry));
        tab.setPayeeRegistry(address(0));
        vm.stopPrank();

        (uint8 code,) = tab.preview(root, stranger, 100_000);
        assertEq(code, 0, "clearing the registry accepts any payee again");
    }

    // -- ERC-8004 identity adapter -------------------------------------

    function testAdapterRequiresOwnedIdentityAndMatchingWallet() public {
        MockERC8004Registry id = new MockERC8004Registry();
        ERC8004IdentityAdapter adapter = new ERC8004IdentityAdapter(address(id), owner);

        id.setAgent(7, stranger, merchant); // agentId 7 is owned by `stranger`, wallet is `merchant`
        vm.prank(owner);
        adapter.setAgent(merchant, 7);

        assertTrue(adapter.isRegistered(merchant), "owned identity + matching wallet");
        assertFalse(adapter.isRegistered(stranger), "unmapped wallet is not an agent");

        id.setAgent(7, stranger, stranger); // the agent rotates its wallet away from the merchant
        assertFalse(adapter.isRegistered(merchant), "a rotated wallet stops being the agent");

        vm.prank(owner);
        adapter.setAgent(stranger, 7);
        assertTrue(adapter.isRegistered(stranger), "the wallet the registry now publishes is accepted");
    }

    function testAdapterRefusesBurnedIdentity() public {
        MockERC8004Registry id = new MockERC8004Registry();
        ERC8004IdentityAdapter adapter = new ERC8004IdentityAdapter(address(id), owner);
        id.setAgent(9, stranger, merchant);
        vm.prank(owner);
        adapter.setAgent(merchant, 9);
        assertTrue(adapter.isRegistered(merchant));

        id.burn(9);
        assertFalse(adapter.isRegistered(merchant), "a burned agent identity is not registered");
    }

    function testAdapterFailsClosedWhenTheRegistryErrors() public {
        RevertingRegistry broken = new RevertingRegistry();
        ERC8004IdentityAdapter adapter = new ERC8004IdentityAdapter(address(broken), owner);
        vm.prank(owner);
        adapter.setAgent(merchant, 3);
        assertFalse(adapter.isRegistered(merchant), "a registry that reverts must not grant access");
    }

    function testAdapterIsOwnerOnly() public {
        MockERC8004Registry id = new MockERC8004Registry();
        ERC8004IdentityAdapter adapter = new ERC8004IdentityAdapter(address(id), owner);
        vm.prank(stranger);
        vm.expectRevert(ERC8004IdentityAdapter.NotOwner.selector);
        adapter.setAgent(merchant, 1);
    }

    function testTabAcceptsAdapterAsItsPayeeRegistry() public {
        MockERC8004Registry id = new MockERC8004Registry();
        ERC8004IdentityAdapter adapter = new ERC8004IdentityAdapter(address(id), owner);
        id.setAgent(11, stranger, merchant);
        vm.prank(owner);
        adapter.setAgent(merchant, 11);

        uint16 root = _openRoot();
        vm.prank(owner);
        tab.setPayeeRegistry(address(adapter));

        _charge(AGENT_PK, root, merchant, 100_000, keccak256("agent-payee"));
        (uint8 code,) = tab.preview(root, stranger, 10_000);
        assertEq(code, 11, "an unmapped wallet is refused by the tab");
    }

    // -- preview code map ----------------------------------------------

    function testUnknownSessionIsCodeTwelve() public {
        (uint8 code,) = tab.preview(999, merchant, 100_000);
        assertEq(code, 12, "unknown session is 12, the registered-payee refusal is 11");
    }
}

/// @dev A registry whose wallet getter always reverts: the adapter must answer false, not bubble.
contract RevertingRegistry is IERC8004IdentityRegistry {
    function ownerOf(uint256) external pure returns (address) {
        return address(1);
    }

    function getAgentWallet(uint256) external pure returns (address) {
        revert("registry offline");
    }
}
