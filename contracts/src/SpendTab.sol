// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";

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
contract SpendTab is EIP712, ReentrancyGuard {
    using SafeERC20 for IERC20;

    // ---------------------------------------------------------------------
    // Types
    // ---------------------------------------------------------------------

    /// @notice A scoped spending authorisation handed to one agent key.
    struct Session {
        address key; // the agent key allowed to sign charges
        uint16 parent; // 0 for a root session, otherwise the session that delegated
        uint64 expiresAt; // unix seconds; a charge after this is refused
        uint32 epochLength; // length of the rolling window, in seconds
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
    uint8 internal constant OK = 0;
    uint8 internal constant INACTIVE = 1;
    uint8 internal constant EXPIRED = 2;
    uint8 internal constant PAYEE = 3;
    uint8 internal constant PER_CHARGE = 4;
    uint8 internal constant WINDOW = 5;
    uint8 internal constant TOTAL = 6;
    uint8 internal constant DEPTH = 7;

    uint8 public constant MAX_DEPTH = 4;
    uint16 public constant ROOT = 0;

    // ---------------------------------------------------------------------
    // Immutables and storage
    // ---------------------------------------------------------------------

    IERC20 public immutable token;
    address public immutable owner;

    uint16 public lastSessionId;
    mapping(uint16 => Session) private _sessions;
    /// @notice Payee allowlist per session. An empty allowlist means "any payee".
    mapping(uint16 => mapping(address => bool)) public payeeAllowed;
    mapping(uint16 => bool) public hasAllowlist;
    /// @notice One charge per order id per session; the same order can never be paid twice.
    mapping(uint16 => mapping(bytes32 => bool)) public orderUsed;

    bytes32 private constant CHARGE_TYPEHASH =
        keccak256("Charge(uint256 sessionId,address payee,uint256 amount,bytes32 orderId,uint256 deadline)");

    // ---------------------------------------------------------------------
    // Events
    // ---------------------------------------------------------------------

    event Deposited(address indexed from, uint256 amount, uint256 balance);
    event Withdrawn(address indexed to, uint256 amount);
    event SessionOpened(
        uint16 indexed sessionId,
        uint16 indexed parent,
        address indexed key,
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
    function deposit(uint256 amount) external {
        if (amount == 0) revert ZeroAmount();
        // Measure the delta so a fee-on-transfer token cannot under-credit the tab.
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
    /// @param parent ROOT for a root session, otherwise the id of a session with `allowDelegate`.
    function openSession(address key, uint16 parent, Policy calldata policy)
        external
        returns (uint16 sessionId)
    {
        if (key == address(0)) revert ZeroAddress();
        if (parent == ROOT) {
            if (msg.sender != owner) revert NotOwner();
        } else {
            Session storage p = _sessions[parent];
            if (p.key == address(0)) revert UnknownSession(parent);
            if (msg.sender != p.key) revert NotSessionKey();
            if (!p.allowDelegate) revert DelegateNotAllowed(parent);
            // A child may never be broader than its parent. Remaining budget is checked
            // dynamically at charge time by walking the chain; these static checks just
            // reject policies that could never be honoured.
            if (policy.perChargeCap > p.perChargeCap || policy.windowCap > p.windowCap) {
                revert InvalidPolicy();
            }
            if (policy.totalCap > p.totalCap) revert InvalidPolicy();
        }
        _validate(policy);

        sessionId = ++lastSessionId;
        _sessions[sessionId] = Session({
            key: key,
            parent: parent,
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

        emit SessionOpened(
            sessionId,
            parent,
            key,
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
    ///         itself (an agent that notices it is compromised can stop its own spending).
    /// @dev Revoking a session also deactivates its direct children. Deeper descendants keep
    ///      their own flag but can no longer charge, because every charge verifies the whole
    ///      ancestor chain.
    function revokeSession(uint16 sessionId) external {
        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        if (msg.sender != owner && msg.sender != s.key) revert NotRevocable();
        s.active = false;
        emit SessionRevoked(sessionId, msg.sender);

        for (uint16 i = 1; i <= lastSessionId; ++i) {
            Session storage child = _sessions[i];
            if (child.active && child.parent == sessionId) {
                child.active = false;
                emit SessionRevoked(i, msg.sender);
            }
        }
    }

    /// @notice Owner-only allowlist edit. With no payee allowlisted, the session may pay anyone.
    function setPayeeAllowed(uint16 sessionId, address payee, bool allowed) external onlyOwner {
        Session storage s = _sessions[sessionId];
        if (s.key == address(0)) revert UnknownSession(sessionId);
        if (payee == address(0)) revert ZeroAddress();
        payeeAllowed[sessionId][payee] = allowed;
        if (allowed) hasAllowlist[sessionId] = true;
        emit PayeeAllowlisted(sessionId, payee, allowed);
    }

    // ---------------------------------------------------------------------
    // Charging
    // ---------------------------------------------------------------------

    /// @notice Settle one signed charge. Callable by anyone (typically the merchant or a
    ///         relayer); the signature must come from the session key it spends under.
    /// @param memo Optional opaque tag (e.g. an invoice or request hash) for the audit trail.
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
        if (ECDSA.recover(_chargeDigest(sessionId, payee, amount, orderId, deadline), signature) != s.key) {
            revert BadSignature();
        }

        _applyPolicy(sessionId, payee, amount);

        // Effects before the external call (checks-effects-interactions).
        orderUsed[sessionId][orderId] = true;

        uint256 available = token.balanceOf(address(this));
        if (amount > available) revert InsufficientBalance(amount, available);
        token.safeTransfer(payee, amount);

        emit Charged(sessionId, payee, amount, orderId, s.key, s.windowSpent, s.totalSpent, memo);
    }

    /// @notice Dry-run a charge: returns (code, failingSessionId) without changing state.
    ///         Codes: 0 ok, 1 inactive, 2 expired, 3 payee, 4 per-charge cap, 5 window cap,
    ///         6 total cap, 7 depth/unknown ancestor. Off-chain agents and the merchant use
    ///         this to refuse a payment before signing or relaying it.
    function preview(uint16 sessionId, address payee, uint128 amount)
        external
        view
        returns (uint8 code, uint16 failingSessionId)
    {
        (code, failingSessionId) = _checkPolicy(sessionId, payee, amount);
    }

    /// @notice Budget left for a session right now, already reduced to the tightest ancestor.
    /// @return windowLeft what may still be spent in the current window
    /// @return totalLeft what may still be spent over the session's life
    /// @return perChargeLeft largest single charge the session may still make
    function remaining(uint16 sessionId)
        external
        view
        returns (uint256 windowLeft, uint256 totalLeft, uint256 perChargeLeft)
    {
        (windowLeft, totalLeft, perChargeLeft) = _remaining(sessionId);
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
    function chargeDigest(uint16 sessionId, address payee, uint128 amount, bytes32 orderId, uint256 deadline)
        external
        view
        returns (bytes32)
    {
        return _chargeDigest(sessionId, payee, amount, orderId, deadline);
    }

    function balance() external view returns (uint256) {
        return token.balanceOf(address(this));
    }

    // ---------------------------------------------------------------------
    // Internals
    // ---------------------------------------------------------------------

    function _chargeDigest(uint16 sessionId, address payee, uint128 amount, bytes32 orderId, uint256 deadline)
        internal
        view
        returns (bytes32)
    {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(CHARGE_TYPEHASH, uint256(sessionId), payee, uint256(amount), orderId, deadline)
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

    function _checkPolicy(uint16 sessionId, address payee, uint128 amount)
        internal
        view
        returns (uint8 code, uint16 failingSessionId)
    {
        if (sessionId == ROOT || _sessions[sessionId].key == address(0)) return (DEPTH, sessionId);
        uint16 id = sessionId;
        for (uint8 d = 0; d < MAX_DEPTH && id != ROOT; ++d) {
            Session storage s = _sessions[id];
            if (!s.active) return (INACTIVE, id);
            if (block.timestamp > s.expiresAt) return (EXPIRED, id);
            if (hasAllowlist[id] && !payeeAllowed[id][payee]) return (PAYEE, id);
            if (amount > s.perChargeCap) return (PER_CHARGE, id);

            uint128 spentInWindow = s.windowSpent;
            if (s.windowStart + s.epochLength <= block.timestamp) spentInWindow = 0;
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
            uint128 spentInWindow = s.windowStart + s.epochLength <= block.timestamp ? 0 : s.windowSpent;
            uint256 w = s.windowCap > spentInWindow ? uint256(s.windowCap - spentInWindow) : 0;
            uint256 t = s.totalCap > s.totalSpent ? uint256(s.totalCap - s.totalSpent) : 0;
            if (w < windowLeft) windowLeft = w;
            if (t < totalLeft) totalLeft = t;
            if (s.perChargeCap < perChargeLeft) perChargeLeft = s.perChargeCap;
            id = s.parent;
        }
        if (id != ROOT) return (0, 0, 0);
    }

    function _windowSpentAfter(uint16 sessionId) internal view returns (uint256) {
        Session storage s = _sessions[sessionId];
        if (s.windowStart + s.epochLength <= block.timestamp) return 0;
        return s.windowSpent;
    }

    // solhint-disable-next-line no-unused-private-class-members

}
