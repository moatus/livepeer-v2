// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

/// The registry of nodes and their operator keys: who is a node, where its
/// USDC half is paid and where it is reached (R-01), and each node's one
/// operator key (R-26), the node itself until a proposed key accepts. Only
/// that key acts for the node. The listing of nodes with a service URI is
/// read by the calls the unmodified on-chain directory makes, under their
/// names: the size, the first, each next, isActiveTranscoder and
/// getServiceURI.
interface IRegistry {
    /// Anyone, at any time, free. Registration is permanent; registering
    /// again changes nothing and is not refused.
    function register() external;

    /// Sets `node`'s payout address. address(0) makes it the node itself
    /// again. Refused with NOT_AUTHORIZED unless the caller is the node's
    /// operator key, then NOT_REGISTERED when `node` is not a node, and
    /// PAYOUT_INVALID when `payout` is the Broker's address.
    function setPayout(address node, address payout) external;

    /// Proposes `next` as `node`'s operator key, replacing any proposal;
    /// proposing the current operator key clears it. Refused with
    /// NOT_AUTHORIZED unless the caller is the operator key, then
    /// NOT_REGISTERED, then OPERATOR_INVALID when `next` is address(0).
    function setOperator(address node, address next) external;

    /// The proposed key takes over, in this call, and the proposal slot
    /// empties. Refused with NOT_AUTHORIZED for any caller but the key in
    /// the node's slot, or when the slot is empty.
    function acceptOperator(address node) external;

    /// Publishes, changes or, with an empty `uri`, clears `node`'s service
    /// URI. A first publication, or one after a clear, puts the node at the
    /// end of the listing; a change keeps its place; a clear takes it out.
    /// The string is not checked, and clearing an empty one is accepted.
    /// Refused with NOT_AUTHORIZED unless the caller is the node's operator
    /// key, then NOT_REGISTERED when `node` is not a node. No stop refuses
    /// it.
    function setServiceURI(address node, string calldata uri) external;

    /// Empty for a node that has none.
    function getServiceURI(address node) external view returns (string memory);

    /// The number of nodes in the listing, not the number registered.
    function getTranscoderPoolSize() external view returns (uint256);

    /// The listing's first node; address(0) when it is empty.
    function getFirstTranscoderInPool() external view returns (address);

    /// The listed node after `node`; address(0) after the last, and for a
    /// node not listed.
    function getNextTranscoderInPool(address node) external view returns (address);

    function isRegistered(address a) external view returns (bool);

    /// The same as isRegistered: a registered node with zero stake is active,
    /// listed or not. It does not mean the validator set.
    function isActiveTranscoder(address a) external view returns (bool);

    /// The node itself until its operator key sets another.
    function payoutOf(address node) external view returns (address);

    /// The node itself until a proposed key accepts.
    function operatorOf(address node) external view returns (address);

    /// address(0) when none is proposed.
    function proposedOperatorOf(address node) external view returns (address);

    /// Whether `caller` may act for `node`: caller == operatorOf(node). It
    /// reads nothing else about the node; whether `node` is registered is
    /// checked after it.
    function mayActFor(address caller, address node) external view returns (bool);

    event NodeRegistered(address indexed node, uint256 round);
    event PayoutSet(address indexed node, address payout);
    event OperatorProposed(address indexed node, address indexed next);
    event OperatorSet(address indexed node, address indexed operator);
    /// A publication, a change or, with an empty `uri`, a clear.
    event ServiceURISet(address indexed node, string uri);

    error NOT_REGISTERED();
    error PAYOUT_INVALID();
    error NOT_AUTHORIZED();
    error OPERATOR_INVALID();
}
