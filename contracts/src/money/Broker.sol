// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {IFeeShareTicketBroker} from "../../interfaces/ITicketBroker.sol";
import {IRoundClock} from "../../interfaces/IRoundClock.sol";
import {IMockUSDC} from "../../interfaces/IMockUSDC.sol";
import {IRegistry} from "../../interfaces/IRegistry.sol";
import {IParameters} from "../../interfaces/IParameters.sol";
import {IUpgrades} from "../../interfaces/IUpgrades.sol";
import {IStakeLedger} from "../../interfaces/IStakeLedger.sol";

/// Holds all USDC: payer accounts, used tickets, fees per round and node,
/// the network share and the holders' pots (rulebook R-03, R-04, R-21,
/// R-22, R-24). The node finds it under the name "TicketBroker" and calls
/// it with the current protocol's names, shapes and ticket hash. The
/// network share leaves it only through drawNetwork, to the executor group
/// 10 of the Parameters names for the round the draw runs in (R-16, R-25).
/// A pot leaves it only through withdrawFees, to the node's holders by
/// their bonds, and releaseFeePots, to the payout of a node that had no
/// stake (R-24).
contract Broker is IFeeShareTicketBroker {
    /// The fee group (R-25): the node cut over 10^6 is its first value.
    uint256 private constant FEE = 1;
    /// The executor group (R-25): the one address that may draw the network
    /// share in a round (R-16 rule 10).
    uint256 private constant BUYBACK_EXECUTOR = 10;
    uint256 private constant ONE = 1_000_000;
    /// One holders' part in a fee share's word: its low 64 bits.
    uint256 private constant PART = type(uint64).max;
    /// Ticket validity (R-22): the creation round and the 2 rounds after it.
    uint256 private constant TICKET_VALIDITY = 2;
    /// Release wait (R-22): a request may be released from its round + 3.
    uint256 private constant RELEASE_WAIT = 3;
    /// What a redemption's write to a per-round slot (a round's fee
    /// total, a node's fees, a node's pot) costs more when the slot holds
    /// 0 than when it already holds a value is 17,100 gas: 20,000 to set a
    /// slot from 0 against 2,900 to change one that is not 0 (EIP-2200),
    /// reading it cold costing the same either way (EIP-2929). A
    /// redemption that raises such a slot from a value spends those 17,100
    /// gas (_spend), so that it needs the same gas limit whether or not it
    /// is its round's first: a limit sized in one round, where the slots
    /// hold values, is exactly enough in the next, where they do not. One
    /// turn of _spend's loop costs 45 gas as this contract is compiled
    /// (solc 0.8.30, optimizer off), and 380 x 45 = 17,100, so the
    /// difference is spent to the unit.
    uint256 private constant TURNS_PER_REWRITE = 380;
    /// A redemption needs the same gas limit whatever its node's fee
    /// share: none, one keeping nothing, or one keeping part (R-24). One
    /// keeping part adds to the node's pot and pays the node's payout. A
    /// redemption that adds to no pot spends in its place what adding to
    /// one from 0 costs (_toPot), and one that pays the payout nothing
    /// spends what paying it costs (redeemWinningTicket). So a share
    /// starting to count at a round start, between a node's estimate and
    /// its send, leaves the limit it estimated exactly enough, whichever
    /// share it starts from and goes to. Each is spent in turns of _burn's
    /// two loops, 45 and 52 gas a turn, so that it is met to the unit:
    /// 607 x 45 + 39 x 52 = 29,343 gas in place of a pot and 353 x 45 +
    /// 20 x 52 = 16,925 in place of a transfer, measured for this contract
    /// as compiled and the test token's transfer to a payout that already
    /// holds USDC. A transfer to a payout holding none costs about 17,000
    /// more and is not covered.
    uint256 private constant TURNS_IN_PLACE_OF_A_POT = 607;
    uint256 private constant LONG_TURNS_IN_PLACE_OF_A_POT = 39;
    uint256 private constant TURNS_IN_PLACE_OF_A_TRANSFER = 353;
    uint256 private constant LONG_TURNS_IN_PLACE_OF_A_TRANSFER = 20;
    /// A ticket whose node amount rounds to 0, such as one settling 1
    /// micro-USDC, adds 0 to a sharing node's pot: it writes the pot with
    /// the value it holds, about 19,900 gas less than writing it from 0.
    /// It spends 440 x 45 + 8 x 52 = 20,216 gas in addition, measured as
    /// above, so that it needs what leaving out the pot needs, to the
    /// unit, and a share starting or stopping to count leaves its limit
    /// enough here too.
    uint256 private constant TURNS_FOR_A_POT_ADDING_0 = 440;
    uint256 private constant LONG_TURNS_FOR_A_POT_ADDING_0 = 8;
    /// Half the secp256k1 order: a larger s is the malleable twin of a
    /// signature and is refused, so a submitter cannot re-roll the win test.
    uint256 private constant HALF_N = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    IMockUSDC private immutable usdc;
    IRegistry private immutable registry;
    IRoundClock private immutable clock;
    /// Where the node cut is read, for the round a fee is redeemed in, and
    /// the executor, for the round a draw runs in (R-03, R-16, R-25).
    IParameters private immutable params;
    /// The upgrade contract, asked whether this contract's side is stopped
    /// (R-27).
    IUpgrades private immutable upgrades;

    /// One balance of a payer: its deposit (node address(0)) or its earmark
    /// for one node, with the release pending on it (R-22). A pending
    /// amount is never above the balance, and a cleared request has
    /// pending and readyRound 0.
    struct Balance {
        uint256 amount;
        uint256 pending;
        uint256 readyRound;
    }

    mapping(address => mapping(address => Balance)) private balance;
    /// Each payer's earmarks less their pending releases, summed, kept on
    /// every change so that no read visits the nodes a payer has named
    /// (R-23).
    mapping(address => uint256) private shownEarmarks;

    mapping(bytes32 => bool) public usedTickets;
    mapping(uint256 => mapping(address => uint256)) public feesOf;
    mapping(uint256 => uint256) public totalFees;
    /// The network share held, plus 1 once first written, so the slot never
    /// returns to 0. A node sizes a redemption's gas by
    /// estimating it; a draw that empties the share before the redemption
    /// runs would otherwise make it write this slot from 0, about 17,000
    /// gas more than the estimate, and it would run out. A slot never
    /// written reads as 0 held. The largest share has no plus one: it is
    /// stored as the largest value with networkHeldIsMax set, which is read
    /// only when this slot holds that value.
    uint256 private networkHeldPlusOne;
    bool private networkHeldIsMax;

    // Everything below is stored after the layout above, which is kept entry
    // for entry, so that this code can replace the code in force behind the
    // same proxy (R-27).

    /// The StakeLedger whose bonds and stake at the start of a round divide
    /// a pot; address(0) until initializeFeeShares sets it, and while it is,
    /// no pot forms.
    address public stakeLedger;

    /// What a round's tickets put in a node's pot, never lowered, and
    /// whether a pot of a round with no stake was paid to the payout. The
    /// mark is in a slot of its own, which no redemption writes.
    struct FeePot {
        uint256 pot;
        bool released;
    }

    /// A node's fee share, stored as the holders' part, 10^6 less what the
    /// node keeps, so that a slot never written reads as keeping all
    /// (R-24). One word: the part in force before round `nextFrom` in bits
    /// 0 to 63, the part from it in bits 64 to 127, and `nextFrom` above;
    /// with no share pending, the two parts are equal. A redemption reads
    /// it with one storage read, whether or not a share is pending.
    mapping(address => uint256) private feeShares;
    mapping(uint256 => mapping(address => FeePot)) private feePots;
    /// holder => node => round => withdrawn.
    mapping(address => mapping(address => mapping(uint256 => bool))) private feesWithdrawn;

    constructor(IMockUSDC usdc_, IRegistry registry_, IRoundClock clock_, IParameters params_, IUpgrades upgrades_) {
        require(address(params_) != address(0) && address(upgrades_) != address(0), "zero address");
        usdc = usdc_;
        registry = registry_;
        clock = clock_;
        params = params_;
        upgrades = upgrades_;
    }

    /// Run by the proxy's creation, when the proxy has no code yet, or by
    /// Upgrades as an upgrade's initialisation call (R-27): never by anyone
    /// else, so an apply without the call cannot be finished by a stranger.
    function initializeFeeShares(address stakeLedger_) external {
        if (msg.sender != address(upgrades) && address(this).code.length != 0) revert NOT_AUTHORIZED();
        if (stakeLedger != address(0)) revert ALREADY_INITIALIZED();
        require(stakeLedger_ != address(0), "zero address");
        stakeLedger = stakeLedger_;
    }

    // --- payer ---------------------------------------------------------

    /// Takes `deposit_ + earmark_` of the caller's USDC (R-21). With
    /// earmark 0 it funds the deposit and names no node. Funding leaves a
    /// pending request as it is (R-22).
    function fund(uint256 deposit_, address node, uint256 earmark_) external {
        _running();
        if (earmark_ == 0) {
            node = address(0);
        } else {
            if (!registry.isRegistered(node)) revert NOT_REGISTERED();
            Balance storage e = balance[msg.sender][node];
            _set(msg.sender, node, e, e.amount + earmark_, e.pending, e.readyRound);
        }
        Balance storage d = balance[msg.sender][address(0)];
        _set(msg.sender, address(0), d, d.amount + deposit_, d.pending, d.readyRound);
        emit Funded(msg.sender, deposit_, node, earmark_);
        require(usdc.transferFrom(msg.sender, address(this), deposit_ + earmark_), "USDC transfer failed");
    }

    /// Asks to take `amount` out of the deposit (node address(0)) or one
    /// earmark, at most its balance (R-22). From now the node is shown the
    /// balance less `amount`. A new request replaces the pending one and
    /// restarts the wait; amount 0 cancels it.
    function requestRelease(address node, uint256 amount) external {
        _running();
        Balance storage b = balance[msg.sender][node];
        if (amount > b.amount) revert AMOUNT_TOO_LARGE();
        uint256 readyRound = amount == 0 ? 0 : clock.currentRound() + RELEASE_WAIT;
        _set(msg.sender, node, b, b.amount, amount, readyRound);
        emit ReleaseRequested(msg.sender, node, amount, readyRound);
    }

    /// Pays the payer its pending amount from the request's round + 3, and
    /// clears the request (R-22).
    function release(address node) external {
        _running();
        Balance storage b = balance[msg.sender][node];
        uint256 amount = b.pending;
        if (amount == 0 || clock.currentRound() < b.readyRound) revert RELEASE_NOT_READY();
        _set(msg.sender, node, b, b.amount - amount, 0, 0);
        emit Released(msg.sender, node, amount);
        require(usdc.transfer(msg.sender, amount), "USDC transfer failed");
    }

    // --- what the node is shown ---------------------------------------

    /// node address(0) is the deposit, as in requestRelease.
    function earmarkOf(address payer, address node)
        external
        view
        returns (uint256 amount, uint256 pending, uint256 readyRound)
    {
        Balance storage b = balance[payer][node];
        return (b.amount, b.pending, b.readyRound);
    }

    /// The deposit less its pending release, and every earmark less its
    /// pending release, summed as fundsRemaining (R-21, R-22). Neither can
    /// fall below 0, since nothing pending is above its balance.
    /// withdrawRound and claimedInCurrentRound are always 0.
    function getSenderInfo(address payer) external view returns (Sender memory, ReserveInfo memory) {
        Balance storage d = balance[payer][address(0)];
        return (Sender(d.amount - d.pending, 0), ReserveInfo(shownEarmarks[payer], 0));
    }

    /// That node's earmark less its pending release: the per-node guarantee
    /// the node checks against the face before it accepts a ticket (R-21).
    function claimableReserve(address payer, address node) external view returns (uint256) {
        if (node == address(0)) return 0;
        Balance storage e = balance[payer][node];
        return e.amount - e.pending;
    }

    // --- redemption -----------------------------------------------------

    /// Anyone may submit a ticket; the node's half goes only to the
    /// recipient's payout address (R-03). Pays min(face, deposit + that
    /// node's earmark), deposit first (R-04), drawing on the whole balance
    /// whatever is pending. Virtual, so that new code for the Broker's proxy
    /// may extend it (R-27).
    function redeemWinningTicket(Ticket calldata t, bytes calldata sig, uint256 recipientRand) public virtual {
        _running();
        bytes32 ticketHash = keccak256(
            abi.encodePacked(
                t.recipient, t.sender, t.faceValue, t.winProb, t.senderNonce, t.recipientRandHash, t.auxData
            )
        );
        uint256 round = _requireValid(t, ticketHash, sig, recipientRand);
        if (!registry.isRegistered(t.recipient)) revert NOT_REGISTERED();

        Balance storage d = balance[t.sender][address(0)];
        Balance storage e = balance[t.sender][t.recipient];
        uint256 fromDeposit = d.amount;
        uint256 fromEarmark = e.amount;
        if (fromDeposit >= t.faceValue) {
            (fromDeposit, fromEarmark) = (t.faceValue, 0);
        } else if (fromDeposit + fromEarmark > t.faceValue) {
            fromEarmark = t.faceValue - fromDeposit;
        }
        uint256 paid = fromDeposit + fromEarmark;
        if (paid == 0) revert NOTHING_TO_PAY();

        usedTickets[ticketHash] = true;
        _draw(t.sender, address(0), d, fromDeposit);
        _draw(t.sender, t.recipient, e, fromEarmark);

        uint256 nodeAmount = _nodeAmount(paid, round);
        uint256 networkAmount = paid - nodeAmount;
        _setNetworkHeld(networkHeld() + networkAmount);
        _addFees(round, t.recipient, paid);

        address payout = registry.payoutOf(t.recipient);
        emit FeeSettled(round, t.recipient, t.sender, ticketHash, paid, nodeAmount, networkAmount, payout);
        uint256 toPayout = nodeAmount - _toPot(t.recipient, round, ticketHash, nodeAmount);
        if (toPayout > 0) require(usdc.transfer(payout, toPayout), "USDC transfer failed");
        else _burn(TURNS_IN_PLACE_OF_A_TRANSFER, LONG_TURNS_IN_PLACE_OF_A_TRANSFER);
    }

    // --- the holders' share of the node's half (R-24) ------------------

    /// Counts from the next round; set again in the same round, the last
    /// one counts. Authority is read from the Registry at execution: who,
    /// then the node named, then the share, as setRewardCut. No stop
    /// refuses it (R-27).
    function setFeeShare(address node, uint256 kept) external {
        if (!registry.mayActFor(msg.sender, node)) revert NOT_AUTHORIZED();
        if (!registry.isRegistered(node)) revert NOT_REGISTERED();
        if (kept > ONE) revert CUT_OUT_OF_RANGE();
        uint256 round = clock.currentRound();
        uint256 inForce = _partIn(feeShares[node], round);
        feeShares[node] = inForce | (ONE - kept) << 64 | (round + 1) << 128;
        emit FeeShareSet(node, kept, round + 1);
    }

    function feeShareOf(address node) external view returns (uint256 kept, uint256 next, uint256 nextFrom) {
        uint256 word = feeShares[node];
        uint256 round = clock.currentRound();
        kept = ONE - _partIn(word, round);
        if (round < word >> 128) return (kept, ONE - (word >> 64 & PART), word >> 128);
        return (kept, kept, 0);
    }

    /// Pays the caller its part of each listed round of `node`'s pots, once
    /// per round: floor(pot x bond / S), with its bond and the node's stake
    /// S at the start of the round, 0 without the division when its bond
    /// was 0.
    function withdrawFees(address node, uint256[] calldata rounds) external {
        _running();
        _over(rounds);
        uint256 amount = 0;
        for (uint256 i = 0; i < rounds.length; i++) {
            mapping(uint256 => bool) storage taken = feesWithdrawn[msg.sender][node];
            if (taken[rounds[i]]) revert ALREADY_CLAIMED();
            taken[rounds[i]] = true;
            amount += _part(msg.sender, node, rounds[i]);
        }
        emit FeesWithdrawn(msg.sender, node, rounds, amount);
        if (amount > 0) require(usdc.transfer(msg.sender, amount), "USDC transfer failed");
    }

    /// Pays the whole pot of each listed round in which `node` had no stake
    /// at the start to its payout as the Registry gives it now, once per
    /// round. A round with stake pays 0 and is not marked; so is every
    /// round while the StakeLedger is not set, when no pot can have formed.
    function releaseFeePots(address node, uint256[] calldata rounds) external {
        _running();
        _over(rounds);
        address ledger = stakeLedger;
        uint256 amount = 0;
        for (uint256 i = 0; i < rounds.length; i++) {
            if (ledger == address(0) || IStakeLedger(ledger).stakeAt(node, rounds[i]) != 0) continue;
            FeePot storage p = feePots[rounds[i]][node];
            if (p.released) revert ALREADY_CLAIMED();
            p.released = true;
            amount += p.pot;
        }
        address payout = registry.payoutOf(node);
        emit FeePotsReleased(node, rounds, amount, payout);
        if (amount > 0) require(usdc.transfer(payout, amount), "USDC transfer failed");
    }

    function feePotOf(uint256 round, address node) external view returns (uint256 pot, bool released) {
        FeePot storage p = feePots[round][node];
        return (p.pot, p.released);
    }

    function feePartOf(address holder, address node, uint256 round)
        external
        view
        returns (uint256 amount, bool withdrawn)
    {
        return (_part(holder, node, round), feesWithdrawn[holder][node][round]);
    }

    // --- the network share --------------------------------------------

    /// The network share held: fees' network halves less what was drawn.
    function networkHeld() public view returns (uint256) {
        uint256 stored = networkHeldPlusOne;
        if (stored == type(uint256).max && networkHeldIsMax) return stored;
        return stored == 0 ? 0 : stored - 1;
    }

    /// Only the executor in force for the current round, group 10: pays
    /// `amount` of the network share to `to`, the address it names (R-16
    /// rule 10). Refused with NOT_AUTHORIZED from any other caller, and from
    /// every caller while group 10 is address(0), then AMOUNT_TOO_LARGE
    /// above networkHeld.
    function drawNetwork(uint256 amount, address to) external {
        _running();
        address executor = address(uint160(params.valuesAt(BUYBACK_EXECUTOR, clock.currentRound())[0]));
        if (msg.sender != executor || executor == address(0)) revert NOT_AUTHORIZED();
        uint256 held = networkHeld();
        if (amount > held) revert AMOUNT_TOO_LARGE();
        _setNetworkHeld(held - amount);
        emit NetworkDrawn(to, amount);
        require(usdc.transfer(to, amount), "USDC transfer failed");
    }

    // --- internals ------------------------------------------------------

    /// R-27: refused STOPPED, before any other refusal, while the USDC stop
    /// is in force.
    function _running() private view {
        if (upgrades.stopped(IUpgrades.Side.USDC)) revert STOPPED();
    }

    /// floor(paid x cut / 10^6), with the node cut in force in `round`, the
    /// round the fee is redeemed in (R-03, R-25). The pending change is read
    /// too, and not used: before a change counts its values are read here,
    /// and from the round it counts in they are read as the values in force,
    /// so a change starting to count at a round start does not raise what a
    /// redemption needs.
    function _nodeAmount(uint256 paid, uint256 round) private view returns (uint256) {
        params.pending(FEE);
        return _millionths(paid, params.valuesAt(FEE, round)[0]);
    }

    /// floor(amount x m / 10^6), split so that no product overflows for any
    /// amount a payer can fund: the node amount's floor and the kept floor.
    function _millionths(uint256 amount, uint256 m) private pure returns (uint256) {
        return amount / ONE * m + amount % ONE * m / ONE;
    }

    /// Adds a fee (never 0) to its node's and its round's totals, and
    /// spends for each that already held a value what writing it from 0
    /// would have cost more.
    function _addFees(uint256 round, address node, uint256 paid) private {
        uint256 fees = feesOf[round][node];
        uint256 total = totalFees[round];
        feesOf[round][node] = fees + paid;
        totalFees[round] = total + paid;
        _spend(_count(fees != 0) + _count(total != 0));
    }

    /// What one ticket's node amount `half` adds to `node`'s pot for
    /// `round`: half less floor(half x k / 10^6), with k the share in force
    /// in `round`, so the odd unit of the kept floor falls to the pot. 0,
    /// reading nothing else and spending what a pot would have cost, while
    /// the node keeps all, and while the StakeLedger is not set. Reads no
    /// stake and no bond (R-24).
    function _toPot(address node, uint256 round, bytes32 ticketHash, uint256 half) private returns (uint256 toPot) {
        uint256 part = _partIn(feeShares[node], round);
        if (part == 0 || stakeLedger == address(0)) {
            _burn(TURNS_IN_PLACE_OF_A_POT, LONG_TURNS_IN_PLACE_OF_A_POT);
            return 0;
        }
        uint256 kept = ONE - part;
        toPot = half - _millionths(half, kept);
        FeePot storage p = feePots[round][node];
        uint256 pot = p.pot;
        p.pot = pot + toPot;
        // A pot raised from a value spends what raising it from 0 would
        // have cost more. Adding 0 to a pot costs the same either way, and
        // spends what leaving out the pot costs more.
        if (toPot == 0) _burn(TURNS_FOR_A_POT_ADDING_0, LONG_TURNS_FOR_A_POT_ADDING_0);
        else _spend(_count(pot != 0));
        emit FeeShared(round, node, ticketHash, kept, toPot);
    }

    /// Spends 17,100 gas in execution for each of `rewrites`,
    /// to the unit: a loop of a fixed number of turns of fixed cost, so
    /// the gas does not depend on the gas left. Spent, not refunded: a
    /// node sizes a redemption's gas limit by estimating it and sends that
    /// limit, and a limit must cover what execution uses before any
    /// refund.
    function _spend(uint256 rewrites) private pure {
        _burn(rewrites * TURNS_PER_REWRITE, 0);
    }

    /// Spends `turns` turns of 45 gas and `longTurns` of 52, as this
    /// contract is compiled: loops of a fixed count, so the gas does not
    /// depend on the gas left. The long turn's write to the scratch word
    /// is there only for its cost; the compiler would remove a step with
    /// no effect.
    function _burn(uint256 turns, uint256 longTurns) private pure {
        assembly {
            for {} turns { turns := sub(turns, 1) } {}
            for {} longTurns { longTurns := sub(longTurns, 1) } { mstore(0, 0) }
        }
    }

    /// 1 for true, 0 for false, with no branch: each slot's rewrite is
    /// counted at the same cost whichever it is.
    function _count(bool b) private pure returns (uint256 n) {
        assembly {
            n := b
        }
    }

    /// The holders' part in force in `round`, from a fee share's word: the
    /// first before `nextFrom`, the second from it. Chosen by arithmetic,
    /// not a branch, so that a redemption costs the same gas whichever it
    /// is, and a share set during a round cannot change what that round's
    /// redemptions cost.
    function _partIn(uint256 word, uint256 round) private pure returns (uint256 part) {
        (uint256 before, uint256 next, uint256 from) = (word & PART, word >> 64 & PART, word >> 128);
        assembly {
            part := xor(next, mul(xor(before, next), lt(round, from)))
        }
    }

    /// A list of rounds of fee pots: refused NO_SUCH_ROUND if it names
    /// round 0, then CLAIM_TOO_EARLY if it names a round not over (R-24).
    function _over(uint256[] calldata rounds) private view {
        uint256 round = clock.currentRound();
        bool early = false;
        for (uint256 i = 0; i < rounds.length; i++) {
            if (rounds[i] == 0) revert NO_SUCH_ROUND();
            early = early || rounds[i] >= round;
        }
        if (early) revert CLAIM_TOO_EARLY();
    }

    /// floor(pot x bond / S), as q x bond + floor(r x bond / S) with pot =
    /// q x S + r, so that no product overflows for any bond the token's
    /// supply allows; 0, reading no stake, for an empty pot or a bond of 0.
    function _part(address holder, address node, uint256 round) private view returns (uint256) {
        uint256 pot = feePots[round][node].pot;
        if (pot == 0) return 0;
        IStakeLedger ledger = IStakeLedger(stakeLedger);
        uint256 bond = ledger.bondAt(holder, node, round);
        if (bond == 0) return 0;
        uint256 stake = ledger.stakeAt(node, round);
        return pot / stake * bond + pot % stake * bond / stake;
    }

    /// Stores `held` as the network share, kept off 0 (networkHeldPlusOne).
    /// The two shares stored as the largest value, it and one less, set
    /// networkHeldIsMax to tell them apart; no other share touches it.
    function _setNetworkHeld(uint256 held) private {
        if (held >= type(uint256).max - 1) networkHeldIsMax = held == type(uint256).max;
        networkHeldPlusOne = held == type(uint256).max ? held : held + 1;
    }

    /// Lowers a balance by what a ticket took, and its pending amount to
    /// the balance left where it is above it; a pending amount that
    /// reaches 0 is cleared, so a later top-up is shown at once (R-22).
    function _draw(address payer, address node, Balance storage b, uint256 taken) private {
        uint256 left = b.amount - taken;
        if (b.pending < left) {
            _set(payer, node, b, left, b.pending, b.readyRound);
        } else {
            _set(payer, node, b, left, left, left == 0 ? 0 : b.readyRound);
        }
    }

    /// The one place a balance changes, so the earmarks shown to the signer
    /// stay summed (R-23).
    function _set(address payer, address node, Balance storage b, uint256 amount, uint256 pending, uint256 readyRound)
        private
    {
        if (node != address(0)) {
            shownEarmarks[payer] = shownEarmarks[payer] - (b.amount - b.pending) + (amount - pending);
        }
        (b.amount, b.pending, b.readyRound) = (amount, pending, readyRound);
    }

    /// Today's checks, in today's order. Returns the current round.
    function _requireValid(Ticket calldata t, bytes32 ticketHash, bytes calldata sig, uint256 recipientRand)
        private
        view
        returns (uint256 round)
    {
        if (t.recipient == address(0) || t.sender == address(0)) revert TICKET_INVALID();
        if (t.auxData.length != 64) revert TICKET_INVALID();
        (uint256 creationRound, bytes32 creationHash) = abi.decode(t.auxData, (uint256, bytes32));
        bytes32 roundHash = clock.blockHashForRound(creationRound);
        // Kept as text: the node treats this revert as final.
        require(roundHash != bytes32(0), "ticket creationRound does not have a block hash");
        if (creationHash != roundHash) revert TICKET_INVALID();
        round = clock.currentRound();
        if (round > creationRound + TICKET_VALIDITY) revert TICKET_EXPIRED();
        if (keccak256(abi.encodePacked(recipientRand)) != t.recipientRandHash) {
            revert TICKET_INVALID();
        }
        if (usedTickets[ticketHash]) revert TICKET_USED();
        if (_signer(ticketHash, sig) != t.sender) revert TICKET_INVALID();
        if (uint256(keccak256(abi.encodePacked(sig, recipientRand))) >= t.winProb) {
            revert TICKET_INVALID();
        }
    }

    /// The Ethereum signed-message signer of `hash`, with v 27 or 28 and a
    /// low s; address(0) for any other signature.
    function _signer(bytes32 hash, bytes calldata sig) private pure returns (address) {
        if (sig.length != 65) return address(0);
        bytes32 r = bytes32(sig[0:32]);
        bytes32 s = bytes32(sig[32:64]);
        uint8 v = uint8(sig[64]);
        if ((v != 27 && v != 28) || uint256(s) > HALF_N) return address(0);
        return ecrecover(keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", hash)), v, r, s);
    }
}
