// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {IClaims} from "../../interfaces/IClaims.sol";
import {ITestLPT, IBurnableTestLPT} from "../../interfaces/ITestLPT.sol";
import {IRegistry} from "../../interfaces/IRegistry.sol";
import {IRoundClock} from "../../interfaces/IRoundClock.sol";
import {ITicketBroker} from "../../interfaces/ITicketBroker.sol";
import {IStakeLedger} from "../../interfaces/IStakeLedger.sol";
import {IScoreSource} from "../../interfaces/IScoreSource.sol";
import {IScores} from "../../interfaces/IScores.sol";
import {IParameters} from "../../interfaces/IParameters.sol";
import {IUpgrades} from "../../interfaces/IUpgrades.sol";
import {RewardMath} from "../math/RewardMath.sol";

/// The one LPT minter (rulebook R-09, R-10, R-12, R-14, R-24). It mints each
/// node's claim and each round's validator and treasury amounts, and holds
/// two kinds of pot until their holders withdraw their parts: each claim's,
/// and each (round, member) validator pot. A part is paid only from its own
/// pot, by transfer, never by a mint; what the floors leave stays here and
/// is never paid.
///
/// Every number a payment depends on is read, never asserted by the caller:
/// the earning round's fees from the Broker; its stake, bonds and cuts from
/// StakeLedger, its validator members from the validator set, and its
/// emission shares, schedule and reward delay from Parameters, all fixed
/// once that round has started (R-25); the score from the score source in
/// force in the round the claim runs in; who may act for the node and its
/// payout address from the Registry at execution.
///
/// Two addresses answer for scores, the same contract in the rewards
/// deployment: the score source, for scoreOf, which Parameters' group 6
/// replaces (R-20, R-25), and the validator set, for membersAt, which stays.
///
/// What the buyback executor buys and does not burn (R-28) it hands over
/// here, and it is paid by transfer, never minted: the treasury's amount at
/// once, V(R) at R's share mint and N(R) through R's claims, into the same
/// pots as the emission's. What R's claims did not pay of N(R) is burned
/// once R's claim window has closed.
///
/// There is no round 0 (R-18): every call that names it is refused with
/// NO_SUCH_ROUND, after who and before anything else.
contract Claims is IClaims {
    /// Parameters' groups read here (R-25).
    uint256 private constant EMISSION = 2;
    uint256 private constant SCHEDULE = 3;
    uint256 private constant REWARD_DELAY = 4;
    uint256 private constant SCORE_SOURCE = 6;
    uint256 private constant BUYBACK_CUTS = 8;
    uint256 private constant BUYBACK_EXECUTOR = 10;
    /// ClaimWindow (R-12): round R with reward delay d is claimable in
    /// R + d to R + d + 21.
    uint256 private constant CLAIM_WINDOW = 21;
    /// A score is 0 to 10^6 (R-11).
    uint256 private constant MAX_SCORE = 1_000_000;
    /// A whole, in millionths: a share of 10^6 makes RewardMath's divisions
    /// divide an amount itself (R-28).
    uint256 private constant ONE = 1_000_000;

    ITestLPT private immutable lpt;
    IRegistry private immutable registry;
    IRoundClock private immutable clock;
    ITicketBroker private immutable broker;
    IStakeLedger private immutable ledger;
    IParameters private immutable params;
    IScores private immutable validators;
    /// The treasury address, fixed at deployment (R-10).
    address private immutable treasury;
    /// The upgrade contract, asked whether this contract's side is stopped
    /// (R-27).
    IUpgrades private immutable upgrades;

    /// One (node, round) entitlement: whether it has been claimed, what the
    /// claim minted, and the pot it left here for the node's holders.
    struct Entitlement {
        bool claimed;
        uint256 paid;
        uint256 pot;
    }

    /// node => earning round => its entitlement.
    mapping(address => mapping(uint256 => Entitlement)) private entitlements;
    /// holder => node => earning round => whether the holder has withdrawn
    /// its part of that claim's pot.
    mapping(address => mapping(address => mapping(uint256 => bool))) private partWithdrawn;
    /// earning round => whether its validator and treasury amounts are minted.
    mapping(uint256 => bool) private minted;

    /// One (round, member) validator pay: what R's share mint paid the
    /// member and the pot it left here for the member's holders. The cut is
    /// the difference. Written once, by that mint; 0s for a node that was no
    /// member of the round.
    struct ValidatorPay {
        uint256 paid;
        uint256 pot;
    }

    /// member => round => its validator pay.
    mapping(address => mapping(uint256 => ValidatorPay)) private validatorPays;
    /// holder => node => round => whether the holder has withdrawn its part
    /// of the node's validator pot for that round: a flag apart from
    /// partWithdrawn, so neither withdrawal takes or blocks the other.
    mapping(address => mapping(address => mapping(uint256 => bool))) private validatorPartWithdrawn;

    /// What was bought and not burned in one round (R-28): the nodes' amount
    /// N(R) and the validators' V(R) handed over in it, what R's claims paid
    /// of N(R), and whether the closing burn has run.
    struct Bought {
        uint256 nodes;
        uint256 validators;
        uint256 paid;
        bool burned;
    }

    /// round => what was bought in it. Appended after every entry above, so
    /// this code replaces the earlier code in place (R-27).
    mapping(uint256 => Bought) private bought;

    constructor(
        ITestLPT lpt_,
        IRegistry registry_,
        IRoundClock clock_,
        ITicketBroker broker_,
        IStakeLedger ledger_,
        IParameters params_,
        IScores validators_,
        address treasury_,
        IUpgrades upgrades_
    ) {
        require(
            address(lpt_) != address(0) && address(registry_) != address(0) && address(clock_) != address(0)
                && address(broker_) != address(0) && address(ledger_) != address(0) && address(params_) != address(0)
                && address(validators_) != address(0) && treasury_ != address(0) && address(upgrades_) != address(0),
            "zero address"
        );
        lpt = lpt_;
        registry = registry_;
        clock = clock_;
        broker = broker_;
        ledger = ledger_;
        params = params_;
        validators = validators_;
        treasury = treasury_;
        upgrades = upgrades_;
    }

    // --- the node's claim (R-12, R-24) --------------------------------------

    /// Refusals in the units section's order: who, then
    /// the round and the node named, then when, then once, then the score.
    function claim(address node, uint256 round) external {
        _running();
        if (!registry.mayActFor(msg.sender, node)) revert IClaims.NOT_AUTHORIZED();
        if (round == 0) revert IClaims.NO_SUCH_ROUND();
        if (!registry.isRegistered(node)) revert IClaims.NOT_REGISTERED();
        uint256 now_ = clock.currentRound();
        // The earning round's reward delay (R-12, R-25).
        uint256 delay = params.valuesAt(REWARD_DELAY, round)[0];
        if (now_ < round || now_ - round < delay) revert IClaims.CLAIM_TOO_EARLY();
        if (now_ - round > delay + CLAIM_WINDOW) revert IClaims.CLAIM_EXPIRED();
        Entitlement storage e = entitlements[node][round];
        if (e.claimed) revert IClaims.ALREADY_CLAIMED();
        // The score source in force in the round the claim runs in (R-20).
        uint256 score = IScoreSource(address(uint160(params.valuesAt(SCORE_SOURCE, now_)[0]))).scoreOf(node);
        if (score > MAX_SCORE) revert IClaims.SCORE_OUT_OF_RANGE();

        (uint256 paid, uint256 boughtPaid) = _rewards(node, round, score);
        // R-24: the cut as at the start of the earning round, of each part.
        uint256 rate = ledger.cutAt(node, round);
        uint256 cut = RewardMath.cutOf(paid, rate);
        uint256 boughtCut = RewardMath.cutOf(boughtPaid, rate);
        // One pot of (round, node), and the whole paid (R-28 rule 3).
        (e.claimed, e.paid, e.pot) = (true, paid + boughtPaid, paid - cut + boughtPaid - boughtCut);

        address payout = registry.payoutOf(node);
        emit IClaims.Claimed(node, round, payout, score, paid, cut, paid - cut);
        if (boughtPaid > 0) _payBought(node, round, payout, boughtPaid, boughtCut);
        if (cut > 0) lpt.mint(payout, cut);
        if (paid - cut > 0) lpt.mint(address(this), paid - cut);
    }

    /// R-28 rule 3: P_b counted in paid(round), and its cut transferred to
    /// the payout; the rest, already held here, is in the claim's pot.
    function _payBought(address node, uint256 round, address payout, uint256 boughtPaid, uint256 boughtCut) private {
        bought[round].paid += boughtPaid;
        emit IClaims.BoughtClaimed(node, round, boughtPaid, boughtCut);
        if (boughtCut > 0) require(lpt.transfer(payout, boughtCut), "transfer failed");
    }

    /// R-08 with the earning round's fees and stake, both fixed since it
    /// ended, and its ceiling and node share. A round with zero total fees
    /// or zero total stake pays its nodes 0, and the claim closes at 0. So
    /// does a node with no stake at the start of the round (R-24). R-28: the
    /// same ratio divides N(round), the nodes' amount of what was bought in
    /// the round, apart: P_b, with a share of 10^6.
    function _rewards(address node, uint256 round, uint256 score)
        private
        view
        returns (uint256 paid, uint256 boughtPaid)
    {
        uint256 totalFee = broker.totalFees(round);
        uint256 totalStake = ledger.totalStakeAt(round);
        if (totalFee == 0 || totalStake == 0) return (0, 0);
        uint256 fee = broker.feesOf(round, node);
        uint256 stake = ledger.stakeAt(node, round);
        paid = RewardMath.nodeReward(
            _ceiling(round), params.valuesAt(EMISSION, round)[0], fee, totalFee, stake, totalStake, score
        );
        uint256 nodes = bought[round].nodes;
        if (nodes != 0) boughtPaid = RewardMath.nodeReward(nodes, ONE, fee, totalFee, stake, totalStake, score);
    }

    /// The caller's parts of `node`'s claims for `rounds`, transferred out of
    /// the pots held here. Any refusal reverts the whole list, so a refused
    /// list moves nothing. A list naming round 0 is refused with
    /// NO_SUCH_ROUND, whatever else it holds.
    function withdrawParts(address node, uint256[] calldata rounds) external {
        _running();
        _noRoundZero(rounds);
        uint256 amount = 0;
        for (uint256 i = 0; i < rounds.length; i++) {
            uint256 round = rounds[i];
            Entitlement storage e = entitlements[node][round];
            if (!e.claimed) revert IClaims.NOT_CLAIMED();
            if (partWithdrawn[msg.sender][node][round]) revert IClaims.ALREADY_CLAIMED();
            partWithdrawn[msg.sender][node][round] = true;
            amount += _part(e.pot, msg.sender, node, round);
        }
        emit IClaims.PartsWithdrawn(msg.sender, node, rounds, amount);
        if (amount > 0) require(lpt.transfer(msg.sender, amount), "transfer failed");
    }

    // --- the round's shares (R-10, R-14) -------------------------------------

    /// Anyone, once `round` has ended, once. R-10's two amounts are minted in
    /// full: the validator amount as each member's cut to its payout, read
    /// now, each member's pot to Claims, and what R-14's division leaves to
    /// the treasury with the treasury amount. With no members, or no stake
    /// among them at the start of the round, the whole validator amount goes
    /// to the treasury.
    ///
    /// Each input is the round's own: the members of `round`, fixed when it
    /// started, and each one's stake and cut at its start. Only the payout
    /// address is read now. The loop runs over the members, at most
    /// 33 (R-13), never over holders or opted-in nodes (R-23).
    function mintRoundShares(uint256 round) external {
        _running();
        if (round == 0) revert IClaims.NO_SUCH_ROUND();
        if (round >= clock.currentRound()) revert IClaims.CLAIM_TOO_EARLY();
        if (minted[round]) revert IClaims.ALREADY_CLAIMED();
        minted[round] = true;
        address[] memory members = validators.membersAt(round);
        uint256[] memory stakes = new uint256[](members.length);
        uint256 totalStake = 0;
        for (uint256 i = 0; i < members.length; i++) {
            stakes[i] = ledger.stakeAt(members[i], round);
            totalStake += stakes[i];
        }
        // R-28 rule 5 is recorded before anything moves; its LPT moves last.
        (uint256[] memory boughtCuts, uint256 boughtLeft) = _divideBought(round, members, stakes, totalStake);
        _mintShares(round, members, stakes, totalStake);
        _moveBought(members, boughtCuts, boughtLeft);
    }

    /// R-10's two amounts for `round`, minted: each member's R-14 pay, its
    /// cut to its payout and its pot to Claims, and the treasury amount with
    /// what the division leaves to the treasury.
    function _mintShares(uint256 round, address[] memory members, uint256[] memory stakes, uint256 totalStake) private {
        // The round's own ceiling and shares (R-07, R-25).
        uint256 c = _ceiling(round);
        uint256[] memory shares = params.valuesAt(EMISSION, round);
        uint256 validatorAmount = RewardMath.amountOf(c, shares[1]);
        uint256 toTreasury = RewardMath.amountOf(c, shares[2]);
        emit IClaims.RoundSharesMinted(round, validatorAmount, toTreasury);
        uint256 paidOut = 0;
        uint256 pots = 0;
        for (uint256 i = 0; i < members.length; i++) {
            (uint256 paid, uint256 pot) = _payMember(members[i], round, c, shares[1], stakes[i], totalStake);
            paidOut += paid;
            pots += pot;
        }
        if (pots > 0) lpt.mint(address(this), pots);
        // The sum of the floors is at most the validator amount (R-14), so
        // this never underflows: the remainder is what the division left.
        lpt.mint(treasury, toTreasury + (validatorAmount - paidOut));
    }

    /// R-14's pay of member `m` of `round`, split as R-24 splits a claim
    /// (B1): the cut, by m's cut at the start of the round, minted to m's
    /// payout address read now; the pot recorded here and returned, for the
    /// caller to mint to Claims with the other members' pots.
    function _payMember(address m, uint256 round, uint256 c, uint256 share, uint256 stake, uint256 totalStake)
        private
        returns (uint256 paid, uint256 pot)
    {
        paid = RewardMath.validatorPayOf(c, share, stake, totalStake);
        uint256 cut = RewardMath.cutOf(paid, ledger.cutAt(m, round));
        pot = paid - cut;
        // Added to what V(round) paid the member (_divideBought): one pot.
        ValidatorPay storage v = validatorPays[m][round];
        (v.paid, v.pot) = (v.paid + paid, v.pot + pot);
        address payout = registry.payoutOf(m);
        emit IClaims.ValidatorPaid(round, m, payout, paid, cut, pot);
        if (cut > 0) lpt.mint(payout, cut);
    }

    /// R-28 rule 5: V(round), what was bought and not burned for the
    /// validators in the round, divided among the same members by the same
    /// stakes, q_m = floor(V x s_m / S), each split by the member's cut at
    /// the start of the round; the rest of q_m, already held here, is the
    /// member's validator pot, to which the emission's is added. Returns each
    /// member's cut, none when V is 0, and what the division leaves, or all
    /// of V with no members or no stake among them, for _moveBought;
    /// nothing moves here.
    function _divideBought(uint256 round, address[] memory members, uint256[] memory stakes, uint256 totalStake)
        private
        returns (uint256[] memory cuts, uint256 left)
    {
        left = bought[round].validators;
        if (left == 0) return (cuts, 0);
        cuts = new uint256[](members.length);
        uint256 amount = left;
        for (uint256 i = 0; i < members.length; i++) {
            address m = members[i];
            uint256 paid = RewardMath.validatorPayOf(amount, ONE, stakes[i], totalStake);
            cuts[i] = RewardMath.cutOf(paid, ledger.cutAt(m, round));
            ValidatorPay storage v = validatorPays[m][round];
            (v.paid, v.pot) = (paid, paid - cuts[i]);
            left -= paid;
            emit IClaims.ValidatorBoughtPaid(round, m, paid, cuts[i]);
        }
    }

    /// Each member's cut of V(round) to its payout, read now, and what the
    /// division left to the treasury, by transfer.
    function _moveBought(address[] memory members, uint256[] memory cuts, uint256 left) private {
        for (uint256 i = 0; i < cuts.length; i++) {
            if (cuts[i] > 0) require(lpt.transfer(registry.payoutOf(members[i]), cuts[i]), "transfer failed");
        }
        if (left > 0) require(lpt.transfer(treasury, left), "transfer failed");
    }

    /// The caller's parts of `node`'s validator pots for `rounds`,
    /// transferred out of the pots held here. Each part is floor(pot x bond
    /// / stake) with the bond and the node's stake at the start of the round,
    /// as a node part is (R-24). A round in which `node` was no member has a
    /// pot of 0 and withdraws as 0. Any refusal reverts the whole list, so a
    /// refused list moves nothing.
    function withdrawValidatorParts(address node, uint256[] calldata rounds) external {
        _running();
        _noRoundZero(rounds);
        uint256 amount = 0;
        for (uint256 i = 0; i < rounds.length; i++) {
            uint256 round = rounds[i];
            if (!minted[round]) revert IClaims.NOT_CLAIMED();
            if (validatorPartWithdrawn[msg.sender][node][round]) revert IClaims.ALREADY_CLAIMED();
            validatorPartWithdrawn[msg.sender][node][round] = true;
            amount += _part(validatorPays[node][round].pot, msg.sender, node, round);
        }
        emit IClaims.ValidatorPartsWithdrawn(msg.sender, node, rounds, amount);
        if (amount > 0) require(lpt.transfer(msg.sender, amount), "transfer failed");
    }

    // --- what is bought and not burned (R-28) -------------------------------

    /// Only the executor group 10 names for the current round. It pulls
    /// `amount` by transferFrom, so it credits only what it received, and
    /// splits it by group 8 for the current round: the treasury's amount is
    /// transferred to the treasury now, the validators' added to V(R) and
    /// the rest to N(R). LPT that reaches Claims any other way is never
    /// paid.
    function creditBought(uint256 amount) external {
        _running();
        uint256 round = clock.currentRound();
        address executor = address(uint160(params.valuesAt(BUYBACK_EXECUTOR, round)[0]));
        if (msg.sender != executor || executor == address(0)) revert IClaims.NOT_AUTHORIZED();
        uint256[] memory cuts = params.valuesAt(BUYBACK_CUTS, round);
        uint256 toTreasury = RewardMath.amountOf(amount, cuts[1]);
        uint256 toValidators = RewardMath.amountOf(amount, cuts[2]);
        uint256 toNodes = amount - toTreasury - toValidators;
        Bought storage b = bought[round];
        b.validators += toValidators;
        b.nodes += toNodes;
        emit IClaims.BoughtCredited(round, amount, toTreasury, toValidators, toNodes);
        require(lpt.transferFrom(msg.sender, address(this), amount), "transfer failed");
        if (toTreasury > 0) require(lpt.transfer(treasury, toTreasury), "transfer failed");
    }

    /// Anyone, once for each round, with no expiry, once `round`'s claim
    /// window has closed (round + d + 22, d its reward delay): burns what
    /// its claims did not pay of N(round) from Claims' own LPT. The pots and
    /// their dust are never burned.
    function burnUnpaid(uint256 round) external {
        _running();
        if (round == 0) revert IClaims.NO_SUCH_ROUND();
        uint256 now_ = clock.currentRound();
        uint256 delay = params.valuesAt(REWARD_DELAY, round)[0];
        if (now_ < round || now_ - round <= delay + CLAIM_WINDOW) revert IClaims.CLAIM_TOO_EARLY();
        Bought storage b = bought[round];
        if (b.burned) revert IClaims.ALREADY_CLAIMED();
        b.burned = true;
        uint256 unpaid = b.nodes - b.paid;
        emit IClaims.UnpaidBurned(round, unpaid);
        if (unpaid > 0) IBurnableTestLPT(address(lpt)).burn(unpaid);
    }

    // --- views --------------------------------------------------------------

    function entitlementOf(address node, uint256 round)
        external
        view
        returns (bool claimed, uint256 paid, uint256 pot)
    {
        Entitlement storage e = entitlements[node][round];
        return (e.claimed, e.paid, e.pot);
    }

    /// 0 until the node has claimed `round`: the pot is fixed by the claim.
    function partOf(address holder, address node, uint256 round)
        external
        view
        returns (uint256 amount, bool withdrawn)
    {
        Entitlement storage e = entitlements[node][round];
        if (e.claimed) amount = _part(e.pot, holder, node, round);
        withdrawn = partWithdrawn[holder][node][round];
    }

    /// 0s when `node` was no member of `round` or its shares are not minted.
    function validatorPayOf(address node, uint256 round)
        external
        view
        returns (uint256 paid, uint256 cut, uint256 pot)
    {
        ValidatorPay storage v = validatorPays[node][round];
        return (v.paid, v.paid - v.pot, v.pot);
    }

    /// 0 until `round`'s shares are minted: the pot is fixed by the mint.
    function validatorPartOf(address holder, address node, uint256 round)
        external
        view
        returns (uint256 amount, bool withdrawn)
    {
        amount = _part(validatorPays[node][round].pot, holder, node, round);
        withdrawn = validatorPartWithdrawn[holder][node][round];
    }

    function sharesMinted(uint256 round) external view returns (bool) {
        return minted[round];
    }

    /// N(round), V(round), paid(round) and whether the closing burn ran.
    function boughtOf(uint256 round) external view returns (uint256, uint256, uint256, bool) {
        Bought storage b = bought[round];
        return (b.nodes, b.validators, b.paid, b.burned);
    }

    /// The ceiling of on-chain round `round` (R-05): its position under the
    /// schedule Parameters holds for it, on the fixed base.
    function _ceiling(uint256 round) private view returns (uint256) {
        uint256[] memory s = params.valuesAt(SCHEDULE, round);
        return RewardMath.ceiling(RewardMath.position(s[0], s[1], s[2], round));
    }

    /// R-18: there is no round 0, and a list that names it is refused.
    function _noRoundZero(uint256[] calldata rounds) private pure {
        for (uint256 i = 0; i < rounds.length; i++) {
            if (rounds[i] == 0) revert IClaims.NO_SUCH_ROUND();
        }
    }

    /// R-24: floor(pot x bond / S), with the holder's bond and the node's
    /// stake at the start of the earning round, so nothing done since moves it.
    /// A node with no stake then has parts of 0, without the division, and
    /// so does an empty pot, without reading StakeLedger.
    function _part(uint256 pot, address holder, address node, uint256 round) private view returns (uint256) {
        if (pot == 0) return 0;
        return RewardMath.partOf(pot, ledger.bondAt(holder, node, round), ledger.stakeAt(node, round));
    }

    /// R-27: refused STOPPED, before any other refusal, while the LPT stop
    /// is in force.
    function _running() private view {
        if (upgrades.stopped(IUpgrades.Side.LPT)) revert STOPPED();
    }
}
