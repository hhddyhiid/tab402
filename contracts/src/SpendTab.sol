// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {SignatureChecker} from "@openzeppelin/contracts/utils/cryptography/SignatureChecker.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";

/// @notice The identity surface a payee registry has to offer: is this address a registered agent?
/// @dev Matches the shape of an ERC-8004 identity registry lookup, so a real registry can be
///      plugged in unchanged; `PayeeRegistry.sol` is the reference implementation used here.
interface IPayeeRegistry {
    function isRegistered(address agent) external view returns (bool);
}

/// @title SpendTab
/// @notice A stablecoin account for AI agents: the owner deposits tUSD8 once and hands an
///         agent a *scoped session key* instead of the money. Every debit is a signed
///         "charge" that this contract checks against the session's policy (per-charge cap,
///         per-window cap, lifetime cap, expiry, payee allowlist) before the token moves.
///         A session may delegate a narrower sub-session to another agent key; the child's
///         charges are checked against the whole ancestor chain, so a delegated agent can
///         never spend more than the key that delegated to it.
/// @dev The agent never holds the token and never needs native gas: it signs an EIP-712
///      `Charge` and the merchant (or any relayer) submits it. Funds stay in this contract
///      until a charge succeeds, so revoking a session instantly removes the ability to spend.
///      The token is assumed to be a standard ERC-20 without transfer fees or rebasing hooks;
///      a fee-on-transfer token would make the merchant receive less than the charged amount.
contract SpendTab is EIP712, ReentrancyGuard {
    using SafeERC20 for IERC20;

    // ---------------------------------------------------------------------
    // Types
    // ---------------------------------------------------------------------

    /// @notice One published price: what a payee charges for one resource key. The resource key is
    ///         the same 32 bytes the charge carries as its `memo`, so a settled charge names both
    ///         the resource and the exact amount the merchant published for it.
    struct Price {
        uint128 amount; // published price in token base units; 0 means "not on the menu"
        bool active; // false once the payee withdraws the entry
        uint64 updatedAt; // when the entry was last written
    }

    /// @notice A scoped spending authorisation handed to one agent key.
    struct Session {
        address key; // the agent key allowed to sign charges (EOA or ERC-1271 wallet)
        uint16 parent; // 0 for a root session, otherwise the session that delegated
        uint8 depth; // 1 for a root session, up to MAX_DEPTH
        uint64 expiresAt; // unix seconds; a charge after this is refused
        uint32 epochLength; // length of the fixed (tumbling) budget window, in seconds
        uint64 windowStart; // start of the current window
        uint128 perChargeCap; // largest single charge
        uint128 windowCap; // most that may be spent inside one window
        uint128 totalCap; // most that may be spent over the session's life
        uint128 windowSpent; // spent inside the current window
        uint128 totalSpent; // spent over the session's life
        bool allowDelegate; // may this session open sub-sessions?
        bool active; // false once revoked
        bytes32 label; // free-form tag (purpose of the session), emitted in events
    }

    /// @notice What one settled charge left behind: who was paid, how much, how it was split
    ///         and when. Written on-chain, so a receipt can be proved without trusting a server.
    struct Receipt {
        address payee;
        address signer;
        uint128 amount; // gross amount debited from the session
        uint128 fee; // facilitator share of `amount` (0 when the tab takes no fee)
        uint64 settledAt;
    }

    /// @notice Policy parameters supplied when a session is opened.
    struct Policy {
        uint128 perChargeCap;
        uint128 windowCap;
        uint128 totalCap;
        uint32 epochLength;
        uint64 expiresAt;
        bool allowDelegate;
        bytes32 label;
    }

    /// @dev Result codes for `preview`, so callers can explain a refusal in plain language.
    ///      The order mirrors the checks `charge` performs.
    uint8 internal constant OK = 0;
    uint8 internal constant INACTIVE = 1;
    uint8 internal constant EXPIRED = 2;
    uint8 internal constant PAYEE = 3;
    uint8 internal constant PER_CHARGE = 4;
    uint8 internal constant WINDOW = 5;
    uint8 internal constant TOTAL = 6;
    uint8 internal constant DEPTH = 7;
    uint8 internal constant ZERO_PAYEE = 8;
    uint8 internal constant ZERO_AMOUNT = 9;
    uint8 internal constant BALANCE = 10;
    uint8 internal constant NOT_REGISTERED = 11;
    uint8 internal constant UNKNOWN = 12;
    uint8 internal constant RESOURCE_NOT_PRICED = 13;
    uint8 internal constant PRICE_MISMATCH = 14;

    uint8 public constant MAX_DEPTH = 4;
    /// @notice Hard ceiling on the facilitator fee: 5% of a settled charge.
    uint16 public constant MAX_FEE_BPS = 500;
    uint16 public constant ROOT = 0;
    /// @notice Bound on the allowlist a session can be opened with, so one call cannot be made
    ///         arbitrarily expensive.
    uint256 public constant MAX_INITIAL_PAYEES = 32;

    // ---------------------------------------------------------------------
    // Immutables and storage
    // ---------------------------------------------------------------------

    IERC20 public immutable token;
    address public immutable owner;

    uint16 public lastSessionId;
    mapping(uint16 => Session) private _sessions;
    /// @notice Payee allowlist per session. Only consulted while `hasAllowlist` is true.
    mapping(uint16 => mapping(address => bool)) public payeeAllowed;

    /// @notice Facilitator fee in basis points, taken from each settled charge. Capped at 5%.
    uint16 public feeBps;
    /// @notice Who receives the facilitator fee. Zero means every charge pays the merchant in full.
    address public facilitator;
    /// @notice Optional payee registry (the ERC-8004 identity surface this tab needs). Zero disables.
    address public payeeRegistry;
    /// @notice One on-chain receipt per settled charge, keyed like `orderUsed`.
    mapping(uint16 => mapping(bytes32 => Receipt)) private _receipts;
    /// @notice Number of payees currently on the allowlist; 0 means the list can be disabled.
    mapping(uint16 => uint32) public allowlistCount;
    /// @notice True while the session's payee allowlist is enforced.
    mapping(uint16 => bool) public hasAllowlist;
    /// @notice One charge per order id per session; the same order can never be paid twice.
    mapping(uint16 => mapping(bytes32 => bool)) public orderUsed;

    /// @notice The published price list: payee => resource key (the charge's `memo`) => price.
    mapping(address => mapping(bytes32 => Price)) private _prices;

    /// @notice When true, a charge is only accepted if `memo` is a resource the payee has
    ///         published and `amount` is exactly the published price. Off by default, so a tab
    ///         keeps working for merchants that do not publish a menu.
    bool public priceListEnforced;

    bytes32 private constant CHARGE_TYPEHASH = keccak256(
        "Charge(uint256 sessionId,address payee,uint256 amount,bytes32 orderId,uint256 deadline,bytes32 memo)"
    );

    // ---------------------------------------------------------------------
    // Events
    // ---------------------------------------------------------------------

    event Deposited(address indexed from, uint256 amount, uint256 balance);
    event Withdrawn(address indexed to, uint256 amount);
    event SessionOpened(
        uint16 indexed sessionId,
        uint16 indexed parent,
        address indexed key,
        uint8 depth,
        uint128 perChargeCap,
        uint128 windowCap,
        uint128 totalCap,
        uint32 epochLength,
        uint64 expiresAt,
        bool allowDelegate,
        bytes32 label
    );
    event SessionRevoked(uint16 indexed sessionId, address indexed by);
    event PayeeAllowlisted(uint16 indexed sessionId, address indexed payee, bool allowed);
    event FeeUpdated(uint16 feeBps, address indexed facilitator);
    event FeePaid(uint16 indexed sessionId, address indexed payee, uint256 merchantAmount, address indexed facilitator, uint256 fee);
    event PayeeRegistryUpdated(address indexed registry);
    event AllowlistToggled(uint16 indexed sessionId, bool enabled);
    /// @notice A payee published, repriced or withdrew one resource.
    event PriceSet(address indexed payee, bytes32 indexed resource, uint128 amount, bool active);
    /// @notice The owner turned the on-chain menu on or off for the whole tab.
    event PriceListEnforced(bool enabled);
    /// @notice The owner cut a live session's caps or expiry without revoking it.
    event SessionTightened(
        uint16 indexed sessionId,
        uint128 perChargeCap,
        uint128 windowCap,
        uint128 totalCap,
        uint64 expiresAt
    );
    event Charged(
        uint16 indexed sessionId,
        address indexed payee,
        uint256 amount,
        bytes32 indexed orderId,
        address signer,
        uint256 windowSpent,
        uint256 totalSpent,
        bytes32 memo
    );

    // ---------------------------------------------------------------------
    // Errors
    // ---------------------------------------------------------------------

    error NotOwner();
    error NotSessionKey();
    error ZeroAddress();
    error ZeroAmount();
    error InvalidPolicy();
    error ExpiryInPast();
    error UnknownSession(uint16 sessionId);
    error SessionInactive(uint16 sessionId);
    error SessionExpired(uint16 sessionId);
    error PayeeNotAllowed(uint16 sessionId, address payee);
    error PerChargeCapExceeded(uint16 sessionId, uint256 amount, uint256 cap);
    error WindowCapExceeded(uint16 sessionId, uint256 amount, uint256 cap);
    error TotalCapExceeded(uint16 sessionId, uint256 amount, uint256 cap);
    error DelegateNotAllowed(uint16 sessionId);
    error DepthExceeded();
    error OrderAlreadyUsed(uint16 sessionId, bytes32 orderId);
    error BadSignature();
    error DeadlineExpired(uint256 deadline);
    error InsufficientBalance(uint256 requested, uint256 available);
    error NotRevocable();
    error TooManySessions();
    error AllowlistEmpty(uint16 sessionId);
    error FeeTooHigh(uint16 feeBps);
    error PayeeNotRegistered(address payee);
    error RegistryNotContract(address registry);
    error NotPayeeOrOwner();
    error ResourceNotPriced(address payee, bytes32 resource);
    error PriceMismatch(address payee, bytes32 resource, uint256 offered, uint256 published);
    error NotTightening();

    // ---------------------------------------------------------------------
    // Construction
    // ---------------------------------------------------------------------

    constructor(IERC20 token_, address owner_) EIP712("Tab402 SpendTab", "1") {
        if (address(token_) == address(0) || owner_ == address(0)) revert ZeroAddress();
        token = token_;
        owner = owner_;
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    // ---------------------------------------------------------------------
    // Funding
    // ---------------------------------------------------------------------

    /// @notice Move `amount` of tUSD8 into the tab. Anyone may top up; the money is the owner's.
    function deposit(uint256 amount) external nonReentrant {
        if (amount == 0) revert ZeroAmount();
        // Credit what actually arrived, so a token that deducts a fee on transfer cannot
        // over-report the deposit.
        uint256 before = token.balanceOf(address(this));
        token.safeTransferFrom(msg.sender, address(this), amount);
        uint256 received = token.balanceOf(address(this)) - before;
        if (received == 0) revert ZeroAmount();
        emit Deposited(msg.sender, received, token.balanceOf(address(this)));
    }

    /// @notice Withdraw idle funds back to the owner. Unspent budget is never locked.
    function withdraw(uint256 amount) external onlyOwner nonReentrant {
        if (amount == 0) revert ZeroAmount();
        uint256 available = token.balanceOf(address(this));
        if (amount > available) revert InsufficientBalance(amount, available);
        token.safeTransfer(owner, amount);
        emit Withdrawn(owner, amount);
    }

    // ---------------------------------------------------------------------
    // Sessions
    // ---------------------------------------------------------------------

    /// @notice Open a root session (owner only) or a delegated sub-session (parent key only).
    /// @param parent ROOT for a root session, otherwise the id of a live session with
    ///        `allowDelegate`.
    /// @param allowPayees Optional initial payee allowlist, applied atomically with the session
    ///        so there is no window in which a freshly opened session may pay anyone.
    function openSession(address key, uint16 parent, Policy calldata policy, address[] calldata allowPayees)
        external
        returns (uint16 sessionId)
    {
        if (key == address(0)) revert ZeroAddress();
        if (allowPayees.length > MAX_INITIAL_PAYEES) revert InvalidPolicy();
        uint8 depth = 1;
        if (parent == ROOT) {
            if (msg.sender != owner) revert NotOwner();
        } else {
            Session storage p = _sessions[parent];
            if (p.key == address(0)) revert UnknownSession(parent);
            if (msg.sender != p.key) revert NotSessionKey();
            // A revoked or expired session can no longer delegate, and neither can any session
            // below a revoked ancestor: otherwise a compromised key would keep spawning children
            // (and burn session ids) after the owner cut it off.
            _requireLiveChain(parent);
            if (!p.allowDelegate) revert DelegateNotAllowed(parent);
            if (p.depth >= MAX_DEPTH) revert DepthExceeded();
            depth = p.depth + 1;
            // A child may never be broader than its parent. Remaining budget is checked
            // dynamically at charge time by walking the chain; these static checks just
            // reject policies that could never be honoured.
            if (policy.perChargeCap > p.perChargeCap || policy.windowCap > p.windowCap) {
                revert InvalidPolicy();
            }
            if (policy.totalCap > p.totalCap) revert InvalidPolicy();
            if (policy.expiresAt > p.expiresAt) revert InvalidPolicy();
        }
        _validate(policy);
        if (lastSessionId == type(uint16).max) revert TooManySessions();

        sessionId = ++lastSessionId;
        _sessions[sessionId] = Session({
            key: key,
            parent: parent,
            depth: depth,
            expiresAt: policy.expiresAt,
            epochLength: policy.epochLength,
            windowStart: uint64(block.timestamp),
            perChargeCap: policy.perChargeCap,
            windowCap: policy.windowCap,
            totalCap: policy.totalCap,
            windowSpent: 0,
            totalSpent: 0,
            allowDelegate: policy.allowDelegate,
            active: true,
            label: policy.label
        });

        for (uint256 i = 0; i < allowPayees.length; ++i) {
            _allowPayee(sessionId, allowPayees[i]);
        }

        emit SessionOpened(
            sessionId,
            parent,
            key,
            depth,
            policy.perChargeCap,
            policy.windowCap,
            policy.totalCap,
            policy.epochLength,
            policy.expiresAt,
            policy.allowDelegate,
            policy.label
        );
    }

    /// @notice Revoke a session. The owner may revoke any session; a session key may revoke
    ///         itself, and an ancestor key may revoke a descendant it delegated to.
    /// @dev Constant cost: this only flips one flag. Descendants keep their own flag, but they
    ///      can no longer charge because every charge verifies the whole ancestor chain —
    ///      `status` and `preview` report which session in the chain refused it.
    function revokeSession(uint16 sessionId) external {
        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        if (msg.sender != owner && msg.sender != s.key && !_isAncestorKey(sessionId, msg.sender)) {
            revert NotRevocable();
        }
        if (!s.active) return; // already revoked: keep the call cheap and idempotent
        s.active = false;
        emit SessionRevoked(sessionId, msg.sender);
    }

    /// @notice Add or remove one payee from a session's allowlist (owner only). Adding the first
    ///         payee enables the allowlist. Removing the last one leaves the session refusing
    ///         every payee — fail closed — until the owner explicitly clears the list with
    ///         `setAllowlistEnabled(id, false)`; an allowlist never opens by itself.
    function setPayeeAllowed(uint16 sessionId, address payee, bool allowed) external onlyOwner {
        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        if (payee == address(0)) revert ZeroAddress();
        _setPayee(sessionId, payee, allowed);
    }

    /// @notice Turn the payee allowlist on or off explicitly (owner only). Enabling requires at
    ///         least one allowed payee, so the owner cannot freeze a session by accident.
    function setAllowlistEnabled(uint16 sessionId, bool enabled) external onlyOwner {
        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        if (enabled && allowlistCount[sessionId] == 0) revert AllowlistEmpty(sessionId);
        hasAllowlist[sessionId] = enabled;
        emit AllowlistToggled(sessionId, enabled);
    }

    // ---------------------------------------------------------------------
    // Charging
    // ---------------------------------------------------------------------

    /// @notice Settle one signed charge. Callable by anyone (typically the merchant or a
    ///         relayer); the signature must come from the session key it spends under.
    /// @param memo The resource key (e.g. `keccak256(path)`), part of the signature so the
    ///        relayer cannot rewrite it. With the price list enforced this is looked up in the
    ///        payee's published menu, which is also the only way a charge can name a resource.
    function charge(
        uint16 sessionId,
        address payee,
        uint128 amount,
        bytes32 orderId,
        uint256 deadline,
        bytes32 memo,
        bytes calldata signature
    ) external nonReentrant {
        if (payee == address(0)) revert ZeroAddress();
        if (amount == 0) revert ZeroAmount();
        if (block.timestamp > deadline) revert DeadlineExpired(deadline);
        if (orderUsed[sessionId][orderId]) revert OrderAlreadyUsed(sessionId, orderId);

        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        // SignatureChecker verifies EOAs and ERC-1271 contract wallets alike.
        if (!SignatureChecker.isValidSignatureNow(s.key, _chargeDigest(sessionId, payee, amount, orderId, deadline, memo), signature)) {
            revert BadSignature();
        }

        // Optional identity gate, checked once and before any budget is touched: when a payee
        // registry is set, only a registered agent address can be paid at all.
        _requireRegisteredPayee(payee);

        // Optional price gate: the resource and the amount must match the payee's own published
        // menu, so a merchant cannot charge one price and settle another, and a payment cannot
        // be silently moved to a different resource at the same price.
        _requirePublishedPrice(payee, memo, amount);

        _applyPolicy(sessionId, payee, amount);

        // Effects before the external call (checks-effects-interactions).
        orderUsed[sessionId][orderId] = true;

        uint256 available = token.balanceOf(address(this));
        if (amount > available) revert InsufficientBalance(amount, available);

        // The merchant keeps 97% and the facilitator 3% (configurable, capped) in the same
        // transaction, so one signature still settles one call for one gas cost.
        uint256 fee = feeFor(amount);
        _receipts[sessionId][orderId] = Receipt({
            payee: payee,
            signer: s.key,
            amount: amount,
            fee: uint128(fee),
            settledAt: uint64(block.timestamp)
        });
        token.safeTransfer(payee, amount - fee);
        if (fee > 0) token.safeTransfer(facilitator, fee);

        emit Charged(sessionId, payee, amount, orderId, s.key, s.windowSpent, s.totalSpent, memo);
        emit FeePaid(sessionId, payee, amount - fee, facilitator, fee);
    }

    /// @notice Set the facilitator fee and who receives it (owner only). A fee above 5% is
    ///         refused so a tab can never be turned into a fee trap; 0 makes settlement free.
    function setFacilitator(uint16 feeBps_, address facilitator_) external onlyOwner {
        if (feeBps_ > MAX_FEE_BPS) revert FeeTooHigh(feeBps_);
        if (feeBps_ > 0 && facilitator_ == address(0)) revert ZeroAddress();
        feeBps = feeBps_;
        facilitator = facilitator_;
        emit FeeUpdated(feeBps_, facilitator_);
    }

    /// @notice Point the tab at a payee registry, or zero to accept any payee (owner only).
    /// @dev Only a contract is accepted: an EOA "registry" would answer nothing and every
    ///      payment would revert with a low-level call failure.
    function setPayeeRegistry(address registry_) external onlyOwner {
        if (registry_ != address(0) && registry_.code.length == 0) revert RegistryNotContract(registry_);
        payeeRegistry = registry_;
        emit PayeeRegistryUpdated(registry_);
    }

    /// @notice Publish, reprice or withdraw one resource. The payee speaks for its own menu; the
    ///         tab's owner may also write an entry (to correct a vendor without a support ticket).
    /// @param resource the resource key, the same bytes32 a charge carries as `memo`
    /// @param amount the price in token base units; refused for an active entry at 0
    function setPrice(address payee, bytes32 resource, uint128 amount, bool active) external {
        if (payee == address(0) || resource == bytes32(0)) revert ZeroAddress();
        if (msg.sender != payee && msg.sender != owner) revert NotPayeeOrOwner();
        if (active && amount == 0) revert ZeroAmount();
        _prices[payee][resource] = Price({amount: amount, active: active, updatedAt: uint64(block.timestamp)});
        emit PriceSet(payee, resource, amount, active);
    }

    /// @notice Turn the on-chain menu on or off for the whole tab (owner only). On means every
    ///         charge must name a priced resource at exactly the published price.
    function setPriceListEnforced(bool enabled) external onlyOwner {
        priceListEnforced = enabled;
        emit PriceListEnforced(enabled);
    }

    /// @notice What a payee charges for one resource. `active == false` means it is not on the
    ///         menu, and with enforcement on nothing can be paid for it.
    function priceOf(address payee, bytes32 resource) external view returns (Price memory) {
        return _prices[payee][resource];
    }

    /// @notice Cut a live session's caps or expiry without revoking it (owner only). Every value
    ///         must stay at or below the current one, so this can only ever narrow a mandate — a
    ///         session that is running away can be slowed down while it keeps its receipts and its
    ///         remaining budget, instead of being killed and re-issued.
    function tightenSession(uint16 sessionId, uint128 perChargeCap, uint128 windowCap, uint128 totalCap, uint64 expiresAt)
        external
        onlyOwner
    {
        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        if (perChargeCap == 0 || windowCap == 0 || totalCap == 0) revert InvalidPolicy();
        if (perChargeCap > windowCap || windowCap > totalCap) revert InvalidPolicy();
        if (expiresAt <= block.timestamp) revert ExpiryInPast();
        if (
            perChargeCap > s.perChargeCap || windowCap > s.windowCap || totalCap > s.totalCap
                || expiresAt > s.expiresAt
        ) revert NotTightening();
        s.perChargeCap = perChargeCap;
        s.windowCap = windowCap;
        s.totalCap = totalCap;
        s.expiresAt = expiresAt;
        emit SessionTightened(sessionId, perChargeCap, windowCap, totalCap, expiresAt);
    }

    /// @notice The fee this tab would take from `amount` right now.
    function feeFor(uint256 amount) public view returns (uint256) {
        if (feeBps == 0 || facilitator == address(0)) return 0;
        return (amount * feeBps) / 10_000;
    }

    /// @notice Dry-run a charge without changing state, with the same checks and order as
    ///         `charge`. Codes: 0 ok, 1 inactive, 2 expired, 3 payee, 4 per-charge cap,
    ///         5 window cap, 6 total cap, 7 depth, 8 zero payee, 9 zero amount, 10 tab balance,
    ///         11 payee not registered in the payee registry, 12 unknown session,
    ///         13 resource not on the payee's published menu, 14 amount differs from the
    ///         published price.
    ///         Signature, deadline and replay are up to the caller.
    function preview(uint16 sessionId, address payee, uint128 amount)
        external
        view
        returns (uint8 code, uint16 failingSessionId)
    {
        return _preview(sessionId, payee, amount, bytes32(0));
    }

    /// @notice What a charge would cost both sides right now: the same refusal code as
    ///         `preview`, the gross amount debited from the session, the fee the tab keeps and
    ///         what the merchant would actually receive. One call quotes a price.
    /// @notice What a charge would cost both sides right now: the same refusal code as
    ///         `preview`, the gross amount debited from the session, the fee the tab keeps and
    ///         what the merchant would actually receive. One call quotes a price.
    function previewCharge(uint16 sessionId, address payee, uint128 amount)
        external
        view
        returns (uint8 code, uint16 failingSessionId, uint256 gross, uint256 fee, uint256 merchantNet)
    {
        (code, failingSessionId) = _preview(sessionId, payee, amount, bytes32(0));
        gross = amount;
        if (code == OK) fee = feeFor(amount);
        merchantNet = gross - fee;
    }

    /// @notice The same quote for a named resource: `resource` is the key the charge will carry
    ///         as its `memo`, so with the price list enforced this is the call that answers
    ///         "would the contract settle exactly this charge?". It also returns what the payee
    ///         published (`published`, 0 when the resource is not on the menu) and whether the
    ///         price list is enforced at all, so a buyer can compare a quote against chain state
    ///         before signing.
    function quote(uint16 sessionId, address payee, uint128 amount, bytes32 resource)
        external
        view
        returns (
            uint8 code,
            uint16 failingSessionId,
            uint256 gross,
            uint256 fee,
            uint256 merchantNet,
            uint128 published,
            bool enforced
        )
    {
        (code, failingSessionId) = _preview(sessionId, payee, amount, resource);
        gross = amount;
        if (code == OK) fee = feeFor(amount);
        merchantNet = gross - fee;
        Price memory p = _prices[payee][resource];
        published = p.active ? p.amount : 0;
        enforced = priceListEnforced;
    }

    /// @notice The receipt of a settled charge, or a zeroed struct when the order was never
    ///         settled under that session. Anyone can read it: it is the on-chain proof of who
    ///         was paid, how much, how it was split, and when.
    function receiptOf(uint16 sessionId, bytes32 orderId) external view returns (Receipt memory) {
        return _receipts[sessionId][orderId];
    }

    function _preview(uint16 sessionId, address payee, uint128 amount, bytes32 memo)
        internal
        view
        returns (uint8 code, uint16 failingSessionId)
    {
        if (payee == address(0)) return (ZERO_PAYEE, sessionId);
        if (amount == 0) return (ZERO_AMOUNT, sessionId);
        if (sessionId == ROOT || _sessions[sessionId].key == address(0)) return (UNKNOWN, sessionId);
        if (payeeRegistry != address(0) && !IPayeeRegistry(payeeRegistry).isRegistered(payee)) {
            return (NOT_REGISTERED, sessionId);
        }
        if (priceListEnforced) {
            Price storage p = _prices[payee][memo];
            if (!p.active || p.amount == 0) return (RESOURCE_NOT_PRICED, sessionId);
            if (amount != p.amount) return (PRICE_MISMATCH, sessionId);
        }
        (code, failingSessionId) = _checkPolicy(sessionId, payee, amount);
        if (code != OK) return (code, failingSessionId);
        if (amount > token.balanceOf(address(this))) return (BALANCE, sessionId);
        return (OK, 0);
    }

    /// @notice Budget left for a session right now. A session whose chain contains a revoked or
    ///         expired ancestor reports zero, and the per-charge figure never exceeds the window
    ///         or lifetime budget still available.
    /// @return windowLeft what may still be spent in the current window
    /// @return totalLeft what may still be spent over the session's life
    /// @return perChargeLeft largest single charge the session may still make
    function remaining(uint16 sessionId)
        external
        view
        returns (uint256 windowLeft, uint256 totalLeft, uint256 perChargeLeft)
    {
        return _remaining(sessionId);
    }

    /// @notice Whether a session can spend at all right now, and which session in its chain
    ///         refuses it when it cannot (0 when it is fine).
    function status(uint16 sessionId) external view returns (bool live, uint16 failingSessionId, uint8 code) {
        if (sessionId == ROOT || _sessions[sessionId].key == address(0)) return (false, sessionId, UNKNOWN);
        uint16 id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (!s.active) return (false, id, INACTIVE);
            if (block.timestamp > s.expiresAt) return (false, id, EXPIRED);
            id = s.parent;
        }
        if (id != ROOT) return (false, id, DEPTH);
        return (true, 0, OK);
    }

    // ---------------------------------------------------------------------
    // Views
    // ---------------------------------------------------------------------

    function session(uint16 sessionId) external view returns (Session memory) {
        return _sessions[sessionId];
    }

    function sessionCount() external view returns (uint16) {
        return lastSessionId;
    }

    /// @notice EIP-712 digest the session key signs for a charge. Exposed for clients.
    function chargeDigest(uint16 sessionId, address payee, uint128 amount, bytes32 orderId, uint256 deadline, bytes32 memo)
        external
        view
        returns (bytes32)
    {
        return _chargeDigest(sessionId, payee, amount, orderId, deadline, memo);
    }

    function balance() external view returns (uint256) {
        return token.balanceOf(address(this));
    }

    // ---------------------------------------------------------------------
    // Internals
    // ---------------------------------------------------------------------

    function _chargeDigest(uint16 sessionId, address payee, uint128 amount, bytes32 orderId, uint256 deadline, bytes32 memo)
        internal
        view
        returns (bytes32)
    {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(CHARGE_TYPEHASH, uint256(sessionId), payee, uint256(amount), orderId, deadline, memo)
            )
        );
    }

    function _validate(Policy calldata p) internal view {
        if (p.perChargeCap == 0 || p.windowCap == 0 || p.totalCap == 0) revert InvalidPolicy();
        if (p.perChargeCap > p.windowCap) revert InvalidPolicy();
        if (p.windowCap > p.totalCap) revert InvalidPolicy();
        if (p.epochLength < 60) revert InvalidPolicy();
        if (p.expiresAt <= block.timestamp) revert ExpiryInPast();
    }

    function _allowPayee(uint16 sessionId, address payee) internal {
        if (payee == address(0)) revert ZeroAddress();
        if (!payeeAllowed[sessionId][payee]) {
            payeeAllowed[sessionId][payee] = true;
            allowlistCount[sessionId] += 1;
            hasAllowlist[sessionId] = true;
            emit PayeeAllowlisted(sessionId, payee, true);
        }
    }

    function _setPayee(uint16 sessionId, address payee, bool allowed) internal {
        bool current = payeeAllowed[sessionId][payee];
        if (current == allowed) return;
        payeeAllowed[sessionId][payee] = allowed;
        if (allowed) {
            allowlistCount[sessionId] += 1;
            hasAllowlist[sessionId] = true;
        } else {
            allowlistCount[sessionId] -= 1;
        }
        emit PayeeAllowlisted(sessionId, payee, allowed);
    }

    /// @dev Reverts unless `sessionId` and every ancestor is active and unexpired.
    function _requireLiveChain(uint16 sessionId) internal view {
        uint16 id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (!s.active) revert SessionInactive(id);
            if (block.timestamp > s.expiresAt) revert SessionExpired(id);
            id = s.parent;
        }
        if (id != ROOT) revert DepthExceeded();
    }

    /// @dev True when `account` is the key of a session in `sessionId`'s ancestor chain.
    function _isAncestorKey(uint16 sessionId, address account) internal view returns (bool) {
        uint16 id = _sessions[sessionId].parent;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (s.key == account) return true;
            id = s.parent;
        }
        return false;
    }

    /// @dev Checks the whole ancestor chain and, only if every level passes, records the
    ///      spend on each level. Reverts with the specific limit and id that refused it.
    ///      `preview` mirrors the same order of checks as result codes, and the test suite
    ///      asserts the two agree for every failure mode.
    function _applyPolicy(uint16 sessionId, address payee, uint128 amount) internal {
        uint16 id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (s.key == address(0)) revert UnknownSession(id);
            if (!s.active) revert SessionInactive(id);
            if (block.timestamp > s.expiresAt) revert SessionExpired(id);
            if (hasAllowlist[id] && !payeeAllowed[id][payee]) revert PayeeNotAllowed(id, payee);
            if (amount > s.perChargeCap) revert PerChargeCapExceeded(id, amount, s.perChargeCap);

            uint128 spentInWindow = s.windowStart + s.epochLength <= block.timestamp ? 0 : s.windowSpent;
            if (uint256(spentInWindow) + amount > s.windowCap) {
                revert WindowCapExceeded(id, amount, s.windowCap);
            }
            if (uint256(s.totalSpent) + amount > s.totalCap) {
                revert TotalCapExceeded(id, amount, s.totalCap);
            }
            id = s.parent;
        }
        if (id != ROOT) revert DepthExceeded();

        id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (s.windowStart + s.epochLength <= block.timestamp) {
                s.windowStart = uint64(block.timestamp);
                s.windowSpent = 0;
            }
            s.windowSpent += amount;
            s.totalSpent += amount;
            id = s.parent;
        }
    }

    /// @dev Reverts unless the tab has no payee registry (anyone may be paid) or the registry
    ///      knows `payee` as a registered agent.
    function _requireRegisteredPayee(address payee) internal view {
        if (payeeRegistry != address(0) && !IPayeeRegistry(payeeRegistry).isRegistered(payee)) {
            revert PayeeNotRegistered(payee);
        }
    }

    /// @dev Reverts unless the price list is off, or `memo` is a resource this payee has
    ///      published and `amount` is exactly its published price.
    function _requirePublishedPrice(address payee, bytes32 memo, uint128 amount) internal view {
        if (!priceListEnforced) return;
        Price storage p = _prices[payee][memo];
        if (!p.active || p.amount == 0) revert ResourceNotPriced(payee, memo);
        if (amount != p.amount) revert PriceMismatch(payee, memo, amount, p.amount);
    }

    function _checkPolicy(uint16 sessionId, address payee, uint128 amount)
        internal
        view
        returns (uint8 code, uint16 failingSessionId)
    {
        uint16 id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (!s.active) return (INACTIVE, id);
            if (block.timestamp > s.expiresAt) return (EXPIRED, id);
            if (hasAllowlist[id] && !payeeAllowed[id][payee]) return (PAYEE, id);
            if (amount > s.perChargeCap) return (PER_CHARGE, id);

            uint128 spentInWindow = s.windowStart + s.epochLength <= block.timestamp ? 0 : s.windowSpent;
            if (uint256(spentInWindow) + amount > s.windowCap) return (WINDOW, id);
            if (uint256(s.totalSpent) + amount > s.totalCap) return (TOTAL, id);

            id = s.parent;
        }
        if (id != ROOT) return (DEPTH, id);
        return (OK, 0);
    }

    function _remaining(uint16 sessionId)
        internal
        view
        returns (uint256 windowLeft, uint256 totalLeft, uint256 perChargeLeft)
    {
        windowLeft = type(uint256).max;
        totalLeft = type(uint256).max;
        perChargeLeft = type(uint256).max;
        if (sessionId == ROOT || _sessions[sessionId].key == address(0)) return (0, 0, 0);

        uint16 id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (!s.active || block.timestamp > s.expiresAt) return (0, 0, 0);
            uint128 spentInWindow = s.windowStart + s.epochLength <= block.timestamp ? 0 : s.windowSpent;
            uint256 w = s.windowCap > spentInWindow ? uint256(s.windowCap - spentInWindow) : 0;
            uint256 t = s.totalCap > s.totalSpent ? uint256(s.totalCap - s.totalSpent) : 0;
            if (w < windowLeft) windowLeft = w;
            if (t < totalLeft) totalLeft = t;
            if (s.perChargeCap < perChargeLeft) perChargeLeft = s.perChargeCap;
            id = s.parent;
        }
        if (id != ROOT) return (0, 0, 0);

        // A single charge can never exceed what the window, the lifetime budget or the tab
        // balance still allow, so this figure is the amount the agent can actually sign for.
        if (windowLeft < perChargeLeft) perChargeLeft = windowLeft;
        if (totalLeft < perChargeLeft) perChargeLeft = totalLeft;
        uint256 bal = token.balanceOf(address(this));
        if (bal < perChargeLeft) perChargeLeft = bal;
    }
}
