// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SpendTab} from "./SpendTab.sol";

/// @title SpendTabFactory
/// @notice Deploys one SpendTab per owner at a deterministic (CREATE2) address, so a merchant
///         or an agent can derive where a user's tab lives before it exists.
contract SpendTabFactory {
    IERC20 public immutable token;

    mapping(address owner => address tab) public tabOf;

    event TabCreated(address indexed owner, address indexed tab);

    error ZeroAddress();
    error TabExists(address tab);
    error NotOwner();

    constructor(IERC20 token_) {
        if (address(token_) == address(0)) revert ZeroAddress();
        token = token_;
    }

    /// @notice Create the caller's tab. Reverts if it already exists.
    function createTab() external returns (address tab) {
        return _create(msg.sender);
    }

    /// @notice Create `owner`'s tab on their behalf, e.g. for a relayer that wants the tab to
    ///         exist before it settles a first payment. Safe for anyone to call: the CREATE2
    ///         initcode embeds the owner, so the deployed tab is always controlled by `owner`
    ///         and nobody else, and a second call reverts.
    function createTabFor(address owner) external returns (address tab) {
        return _create(owner);
    }

    /// @notice Address of `owner`'s tab, whether or not it has been deployed yet.
    function computeTabAddress(address owner) public view returns (address) {
        bytes32 initCodeHash =
            keccak256(abi.encodePacked(type(SpendTab).creationCode, abi.encode(token, owner)));
        return address(
            uint160(uint256(keccak256(abi.encodePacked(bytes1(0xff), address(this), _salt(owner), initCodeHash))))
        );
    }

    function _create(address owner) internal returns (address tab) {
        if (owner == address(0)) revert ZeroAddress();
        if (tabOf[owner] != address(0)) revert TabExists(tabOf[owner]);
        tab = address(new SpendTab{salt: _salt(owner)}(token, owner));
        tabOf[owner] = tab;
        emit TabCreated(owner, tab);
    }

    function _salt(address owner) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked("tab402.spendtab.v1", owner));
    }
}
