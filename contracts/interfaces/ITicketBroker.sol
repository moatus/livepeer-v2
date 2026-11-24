// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

/// Holds all USDC: payer accounts, used tickets, fees per round and node,
/// and the network share (rulebook R-03, R-04, R-21, R-22). The node finds
/// it under the name "TicketBroker" and calls it with the current
/// protocol's names, shapes and ticket hash.
interface ITicketBroker {
    struct Ticket {
        address recipient;
        address sender;
        uint256 faceValue;
        uint256 winProb;
        uint256 senderNonce;
        bytes32 recipientRandHash;
        bytes auxData;
    }

    struct Sender {
        uint256 deposit;
        uint256 withdrawRound;
    }

    struct ReserveInfo {
        uint256 fundsRemaining;
        uint256 claimedInCurrentRound;
    }

    /// Takes `deposit + earmark` of the caller's USDC. With earmark 0 it funds
    /// the deposit and names no node. Refused with NOT_REGISTERED when an
    /// earmark names an address that is not a registered node.
    function fund(uint256 deposit, address node, uint256 earmark) external;

    /// node address(0) is the deposit. At most the balance, or refused with
    /// AMOUNT_TOO_LARGE. Replaces a pending request and restarts its wait;
    /// amount 0 cancels.
    function requestRelease(address node, uint256 amount) external;

    /// From the request's round + 3. Refused with RELEASE_NOT_READY when
    /// none is pending or before its round.
    function release(address node) external;

    /// node address(0) is the deposit, as in requestRelease.
    function earmarkOf(address payer, address node)
        external
        view
        returns (uint256 amount, uint256 pending, uint256 readyRound);

    /// Sender.deposit is the deposit less its pending release, never below 0;
    /// withdrawRound is 0. ReserveInfo.fundsRemaining is the sum of each
    /// earmark less its pending release, each never below 0;
    /// claimedInCurrentRound is 0.
    function getSenderInfo(address payer) external view returns (Sender memory, ReserveInfo memory);

    /// That node's earmark less its pending release, never below 0.
    function claimableReserve(address payer, address node) external view returns (uint256);

    function usedTickets(bytes32 ticketHash) external view returns (bool);

    /// Anyone may submit a ticket; the node's half goes only to the
    /// recipient's payout address. Pays min(face, deposit + that node's
    /// earmark), deposit first.
    function redeemWinningTicket(Ticket calldata t, bytes calldata sig, uint256 recipientRand) external;

    function feesOf(uint256 round, address node) external view returns (uint256);

    function totalFees(uint256 round) external view returns (uint256);

    function networkHeld() external view returns (uint256);

    event Funded(address indexed payer, uint256 deposit, address indexed node, uint256 earmark);
    event ReleaseRequested(address indexed payer, address indexed node, uint256 amount, uint256 readyRound);
    event Released(address indexed payer, address indexed node, uint256 amount);
    event FeeSettled(
        uint256 indexed round,
        address indexed node,
        address indexed payer,
        bytes32 ticketHash,
        uint256 gross,
        uint256 nodeAmount,
        uint256 networkAmount,
        address payout
    );

    error NOT_REGISTERED();
    error TICKET_EXPIRED();
    error TICKET_USED();
    error TICKET_INVALID();
    error NOTHING_TO_PAY();
    error AMOUNT_TOO_LARGE();
    error RELEASE_NOT_READY();
    // And the kept revert text "ticket creationRound does not have a block
    // hash", for a creation round not started, which the node treats as final.
}

/// The broker with network-share withdrawals (R-16): ITicketBroker and the
/// draw of the network share by the executor that group 10 of the Parameters
/// names for the round the draw runs in.
interface INetworkShareTicketBroker is ITicketBroker {
    /// Only the executor in force for the current round (R-25 group 10):
    /// pays `amount` of the network share to `to`, the address it names,
    /// and lowers networkHeld by it. Refused with NOT_AUTHORIZED from any
    /// other caller, and from every caller while group 10 is address(0),
    /// then AMOUNT_TOO_LARGE above networkHeld. No limit on a round's draws.
    function drawNetwork(uint256 amount, address to) external;

    event NetworkDrawn(address indexed to, uint256 amount);

    error NOT_AUTHORIZED();
    /// Refused before any other refusal while R-27's USDC stop is in force.
    error STOPPED();
}

/// The holders' share of a node's USDC half (R-24). Untouched storage reads
/// as every node keeping its whole half.
interface IFeeShareTicketBroker is INetworkShareTicketBroker {
    /// Once: the StakeLedger whose bonds and stake at the start of a round
    /// divide a pot. Only as the upgrade's initialisation call (the caller
    /// is the upgrade contract) or during the proxy's creation; otherwise
    /// NOT_AUTHORIZED, and ALREADY_INITIALIZED once set. Until it is set,
    /// every redemption pays the whole half and forms no pot.
    function initializeFeeShares(address stakeLedger_) external;

    function stakeLedger() external view returns (address);

    /// `kept` is what the node KEEPS of its USDC half, over 10^6; its
    /// holders get the rest. The reverse of today's protocol's feeShare.
    /// Counts from the next round. Refused NOT_AUTHORIZED unless
    /// Registry.mayActFor(caller, node), then NOT_REGISTERED, then
    /// CUT_OUT_OF_RANGE above 10^6. No stop refuses it.
    function setFeeShare(address node, uint256 kept) external;

    /// The share in force this round, and the one counting from `nextFrom`
    /// (next = kept, nextFrom = 0 when none is pending). 10^6 if never set.
    function feeShareOf(address node) external view returns (uint256 kept, uint256 next, uint256 nextFrom);

    /// R-24's withdrawal: from round + 1, the holder's floor(pot x bond / S)
    /// for each listed round, with its bond and S at the start of the round,
    /// to itself. Refused STOPPED under the USDC stop, then NO_SUCH_ROUND if
    /// the list names round 0, CLAIM_TOO_EARLY for a round not over, and
    /// ALREADY_CLAIMED for a round already withdrawn or named twice.
    function withdrawFees(address node, uint256[] calldata rounds) external;

    /// R-24's release: from round + 1, the whole pot of each listed round
    /// whose stake at its start was 0, to the node's payout as the Registry
    /// gives it now; a listed round with stake pays 0 and is not marked.
    /// Anyone may call it. Refused as withdrawFees is, ALREADY_CLAIMED for a
    /// round with no stake already released or named twice.
    function releaseFeePots(address node, uint256[] calldata rounds) external;

    /// `pot` is everything added in `round`, never lowered; `released` is
    /// true once a stakeless round's pot has been paid to the payout.
    function feePotOf(uint256 round, address node) external view returns (uint256 pot, bool released);

    /// `amount` is the entitlement, unchanged after withdrawal.
    function feePartOf(address holder, address node, uint256 round)
        external
        view
        returns (uint256 amount, bool withdrawn);

    /// For each ticket redeemed at k < 10^6 with the StakeLedger set.
    /// `toPot` is this ticket's addition, not the running pot.
    event FeeShared(uint256 indexed round, address indexed node, bytes32 ticketHash, uint256 kept, uint256 toPot);
    event FeeShareSet(address indexed node, uint256 kept, uint256 fromRound);
    event FeesWithdrawn(address indexed holder, address indexed node, uint256[] rounds, uint256 amount);
    /// One per call that is not refused; `amount` may be 0.
    event FeePotsReleased(address indexed node, uint256[] rounds, uint256 amount, address payout);

    error CUT_OUT_OF_RANGE();
    error CLAIM_TOO_EARLY();
    error ALREADY_CLAIMED();
    error NO_SUCH_ROUND();
    error ALREADY_INITIALIZED();
}
