// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// @notice The read surface of an ERC-8004 identity registry that Tab402 needs.
/// @dev ERC-8004 agents are ERC-721 tokens (`agentId`) whose working address is published as the
///      "agent wallet". Both getters below are part of that registry's public interface; an
///      implementation that does not follow ERC-721 `ownerOf` has no agent ownership to prove.
interface IERC8004IdentityRegistry {
    function ownerOf(uint256 agentId) external view returns (address);

    function getAgentWallet(uint256 agentId) external view returns (address);
}

/// @title ERC8004IdentityAdapter
/// @notice Bridges an ERC-8004 identity registry to the single lookup a `SpendTab` performs
///         (`isRegistered(address)`), so a tab can require that every payee is a known agent
///         without the tab itself knowing anything about ERC-721 or agent metadata.
/// @dev A payee counts as registered only when all three hold:
///        1. the operator mapped a non-zero `agentId` to that payee address,
///        2. the identity registry still has a live owner for the `agentId` (an agent whose
///           identity was burned or never minted is not an agent any more), and
///        3. the registry's `getAgentWallet(agentId)` is exactly the payee address, i.e. the
///           agent's declared wallet has not been rotated to someone else.
///      The mapping lives here rather than in the registry because ERC-8004 indexes agents by
///      `agentId`, not by wallet; the adapter is the only contract that has to know the pair.
contract ERC8004IdentityAdapter {
    IERC8004IdentityRegistry public immutable registry;
    address public owner;

    /// @notice The ERC-8004 agent id this operator associates with a payee wallet.
    /// @dev Zero means "not mapped" and therefore not registered.
    mapping(address payee => uint256 agentId) public agentIdOf;

    event OwnershipTransferred(address indexed from, address indexed to);
    event AgentMapped(address indexed payee, uint256 agentId);

    error NotOwner();
    error ZeroAddress();

    constructor(address registry_, address owner_) {
        if (registry_ == address(0) || owner_ == address(0)) revert ZeroAddress();
        registry = IERC8004IdentityRegistry(registry_);
        owner = owner_;
        emit OwnershipTransferred(address(0), owner_);
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    /// @notice Associate a payee wallet with its ERC-8004 agent id (owner only).
    /// @dev Passing `agentId = 0` removes the mapping. The adapter does not verify the pair at
    ///      registration time: `isRegistered` re-reads the registry on every charge, so a wallet
    ///      rotated away inside the registry is refused immediately even if this mapping stays.
    function setAgent(address payee, uint256 agentId) external onlyOwner {
        if (payee == address(0)) revert ZeroAddress();
        agentIdOf[payee] = agentId;
        emit AgentMapped(payee, agentId);
    }

    /// @notice Mirror of the operator's own authority on an identity registry: only the holder of
    ///         the agent id may publish the wallet, so only the adapter owner maps them here.
    function transferOwnership(address to) external onlyOwner {
        if (to == address(0)) revert ZeroAddress();
        owner = to;
        emit OwnershipTransferred(msg.sender, to);
    }

    /// @notice True when `payee` is a live, currently-owned ERC-8004 agent and its registered
    ///         wallet is this exact address. Fails closed on every registry error.
    function isRegistered(address payee) external view returns (bool) {
        uint256 agentId = agentIdOf[payee];
        if (agentId == 0) return false;

        try registry.ownerOf(agentId) returns (address identityOwner) {
            if (identityOwner == address(0)) return false;
        } catch {
            return false;
        }

        try registry.getAgentWallet(agentId) returns (address wallet) {
            return wallet != address(0) && wallet == payee;
        } catch {
            return false;
        }
    }
}
