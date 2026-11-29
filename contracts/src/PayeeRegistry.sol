// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// @title PayeeRegistry
/// @notice A minimal payee identity registry for Tab402: an owner-curated list of agent addresses
///         that a spending tab is willing to pay. It implements the single lookup a tab needs —
///         `isRegistered(address)` — which is the same shape an ERC-8004 identity registry exposes,
///         so a real registry can replace this contract without touching `SpendTab`.
/// @dev Deliberately small: registration is owner-gated (an operator curating its merchant set),
///      there is no token, no upgrade path and no per-account storage beyond one mapping. A tab that
///      sets `payeeRegistry` refuses every payee not registered here, which turns "the agent may
///      only pay people we vetted" into a contract-level rule instead of a merchant policy.
contract PayeeRegistry {
    address public owner;
    mapping(address => bool) public isRegistered;
    mapping(address => bytes32) public metadataHash;  // e.g. a hash of the agent's public profile

    event OwnershipTransferred(address indexed from, address indexed to);
    event PayeeSet(address indexed agent, bool registered, bytes32 metadataHash);

    error NotOwner();
    error ZeroAddress();

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    constructor(address owner_) {
        if (owner_ == address(0)) revert ZeroAddress();
        owner = owner_;
        emit OwnershipTransferred(address(0), owner_);
    }

    function setPayee(address agent, bool registered_, bytes32 metadataHash_) external onlyOwner {
        if (agent == address(0)) revert ZeroAddress();
        isRegistered[agent] = registered_;
        metadataHash[agent] = registered_ ? metadataHash_ : bytes32(0);
        emit PayeeSet(agent, registered_, metadataHash_);
    }

    function setPayees(address[] calldata agents, bool registered_) external onlyOwner {
        for (uint256 i = 0; i < agents.length; ++i) {
            if (agents[i] == address(0)) revert ZeroAddress();
            isRegistered[agents[i]] = registered_;
            if (!registered_) metadataHash[agents[i]] = bytes32(0);
            emit PayeeSet(agents[i], registered_, metadataHash[agents[i]]);
        }
    }

    function transferOwnership(address to) external onlyOwner {
        if (to == address(0)) revert ZeroAddress();
        owner = to;
        emit OwnershipTransferred(msg.sender, to);
    }
}
