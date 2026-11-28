// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm, Vm} from "./Vm.sol";
import {RewardLedgerRunner} from "./RewardLedgerRunner.sol";
import {Broker} from "../src/money/Broker.sol";
import {ITicketBroker, IFeeShareTicketBroker} from "../interfaces/ITicketBroker.sol";

/// A holder's share of its node's USDC half (rulebook R-24), behind the
/// Broker's proxy on a rewards deployment: every `fee-split` and fee
/// `ledger` case that rulebook v7 adds, read from v7's examples, with R-21's
/// identity checked after every step; the Broker's one initialisation; and
/// the gas of a redemption, which no share or bond made in its round
/// changes.
contract FeeShareTest is RewardLedgerRunner {
    uint256 internal constant ONE = 1_000_000;

    /// Each (round, node) a redeem step paid, once.
    uint256[] internal potRound;
    address[] internal potNode;
    /// What withdrawals paid each holder a withdraw step names, and releases
    /// each payout in force at a release step, refused steps included, as
    /// their USDC rose, by address in the order first named.
    address[] internal withdrawer;
    uint256[] internal withdrawnBy;
    address[] internal releasedTo;
    uint256[] internal releasedBy;
    uint256 internal withdrawnAll;
    uint256 internal releasedAll;
    /// Each case whose replay checked its last figure.
    string[] internal replayed;

    function setUp() external {
        loadVectors("october-main-text-v9");
    }

    // --- the shared examples ------------------------------------------------

    /// Every case rulebook v7 adds to v6's, found by comparing the two
    /// examples files, read from the loaded examples and run by its kind, each on a
    /// fresh deployment. The cases v8 adds are Claims.t.sol's,
    /// Parameters.t.sol's and Upgrades.t.sol's. A
    /// case counts as run only when its replay has checked its last figure;
    /// a kind with no replay here fails. The `upgrades` cases v7 adds are not
    /// counted here: test_upgrades_cases_v7_adds in Upgrades.t.sol finds them
    /// the same way and counts each once its replay has checked its last
    /// step.
    function test_every_case_v7_adds() external {
        (string[] memory ids, string[] memory kinds) = casesAdded("october-main-text-v6", "october-main-text-v7");
        uint256 here = 0;
        for (uint256 i = 0; i < ids.length; i++) {
            if (eq(kinds[i], "upgrades")) continue;
            here++;
            try this.replay(ids[i], kinds[i]) {}
            catch Error(string memory why) {
                revert(string.concat(ids[i], ": ", why));
            }
        }
        require(here > 0, "v7 adds no case replayed here");
        expectEq(replayed.length, here, "cases v7 adds, replayed");
        for (uint256 i = 0; i < ids.length; i++) {
            if (eq(kinds[i], "upgrades")) continue;
            uint256 n = 0;
            for (uint256 j = 0; j < replayed.length; j++) {
                if (eq(replayed[j], ids[i])) n++;
            }
            expectEq(n, 1, string.concat("replays of ", ids[i]));
        }
    }

    /// One case, by its kind, on a fresh deployment and a cleared runner.
    function replay(string memory id, string memory kind) external {
        require(msg.sender == address(this), "the test only");
        resetFeeRunner();
        if (eq(kind, "fee-split")) {
            split(id);
        } else if (eq(kind, "ledger")) {
            deployRewards();
            rewardSteps(id);
        } else {
            revert(string.concat("no replay for kind ", kind));
        }
        replayed.push(id);
    }

    function resetFeeRunner() internal {
        resetRunner();
        delete potRound;
        delete potNode;
        delete withdrawer;
        delete withdrawnBy;
        delete releasedTo;
        delete releasedBy;
        withdrawnAll = 0;
        releasedAll = 0;
    }

    /// One ticket of `gross_micro_usdc`, redeemed by N in round 2 at the
    /// share N set in round 1, with each holder of `bonds_wei` bonded to N
    /// in round 1; then, in round 3, each holder withdraws round 2 and K
    /// releases it. R-21's identity is checked after every step.
    function split(string memory id) internal {
        deployRewards();
        string memory c = string.concat(".cases[", vm.toString(caseIndex(id)), "]");
        string[] memory hs = splitSetUp(id, c);
        uint256 pot = splitTicket(id, c);
        splitWithdrawals(id, c, hs, pot);
    }

    /// Round 1: N sets the case's share, each holder bonds and P funds the
    /// ticket. Returns the holders.
    function splitSetUp(string memory id, string memory c) internal returns (string[] memory hs) {
        address n = who("N");
        register("N");
        remember(lptNodes, "N");
        bytes memory set = abi.encodeCall(Broker.setFeeShare, (n, num(c, ".inputs.kept_millionths")));
        expectDone(as_(n, address(broker), set), "N sets its share");
        holdsEverything(string.concat(id, ": share set"));
        hs = vm.parseJsonKeys(vectors, string.concat(c, ".inputs.bonds_wei"));
        for (uint256 i = 0; i < hs.length; i++) {
            uint256 bond = num(c, string.concat(".inputs.bonds_wei.", hs[i]));
            remember(holders, hs[i]);
            lpt.transfer(who(hs[i]), bond);
            expectDone(bondAs(who(hs[i]), n, bond), string.concat(hs[i], " bonds"));
            holdsEverything(string.concat(id, ": ", hs[i], " bonds"));
        }
        remember(payers, "P");
        expectDone(fund("P", num(c, ".inputs.gross_micro_usdc"), address(0), 0), "P funds");
        holdsEverything(string.concat(id, ": P funds"));
    }

    /// Round 2: the ticket, and the split it made. Returns the pot.
    function splitTicket(string memory id, string memory c) internal returns (uint256 pot) {
        address n = who("N");
        string memory x = string.concat(c, ".expected");
        toRound(2);
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) =
            ticket(id, "P", n, 2, num(c, ".inputs.gross_micro_usdc"));
        expectDone(redeem(t, sig, rand), "the ticket");
        rememberPot(2, n);
        holdsEverything(string.concat(id, ": the ticket"));
        (pot,) = broker.feePotOf(2, n);
        uint256 payout = usdc.balanceOf(n);
        expectEq(broker.networkHeld(), num(x, ".network_micro_usdc"), "network");
        expectEq(payout + pot, num(x, ".node_micro_usdc"), "node");
        expectEq(payout, num(x, ".payout_micro_usdc"), "payout");
        expectEq(pot, num(x, ".pot_micro_usdc"), "pot");
    }

    /// Round 3: each holder withdraws round 2, then K releases it.
    function splitWithdrawals(string memory id, string memory c, string[] memory hs, uint256 pot) internal {
        string memory x = string.concat(c, ".expected");
        toRound(3);
        uint256[] memory r2 = new uint256[](1);
        r2[0] = 2;
        expectEq(vm.parseJsonKeys(vectors, string.concat(x, ".parts_micro_usdc")).length, hs.length, "holders");
        uint256 parts = 0;
        for (uint256 i = 0; i < hs.length; i++) {
            (bytes memory refused, uint256 part) = withdraw(who(hs[i]), who("N"), r2);
            expectDone(refused, string.concat(hs[i], " withdraws"));
            holdsEverything(string.concat(id, ": ", hs[i], " withdraws"));
            expectEq(part, num(x, string.concat(".parts_micro_usdc.", hs[i])), string.concat("part ", hs[i]));
            parts += part;
        }
        (bytes memory no, uint256 released) = releasePots(who("K"), who("N"), r2);
        expectDone(no, "K releases");
        holdsEverything(string.concat(id, ": K releases"));
        expectEq(released, num(x, ".released_micro_usdc"), "released");
        expectEq(pot - parts - released, num(x, ".left_micro_usdc"), "left in the pot");
    }

    // --- the fee steps ------------------------------------------------------

    function act(string memory s, string memory action) internal override returns (bytes memory refused) {
        if (eq(action, "set_fee_share")) {
            bytes memory data = abi.encodeCall(Broker.setFeeShare, (who(str(s, ".node")), num(s, ".kept_millionths")));
            return as_(callerOr(s), address(broker), data);
        }
        if (eq(action, "withdraw_fees")) {
            (refused,) = withdraw(holder(s), who(str(s, ".node")), numList(s, ".rounds"));
            return refused;
        }
        if (eq(action, "release_fee_pots")) {
            (refused,) = releasePots(who(str(s, ".caller")), who(str(s, ".node")), numList(s, ".rounds"));
            return refused;
        }
        if (eq(action, "redeem")) {
            refused = super.act(s, action);
            if (refused.length == 0) rememberPot(clock.currentRound(), who(str(s, ".node")));
            return refused;
        }
        return super.act(s, action);
    }

    /// `h` withdraws its parts of `node`'s pots of `rounds`: what it was
    /// paid is its USDC's rise, and FeesWithdrawn's amount.
    function withdraw(address h, address node_, uint256[] memory rounds)
        internal
        returns (bytes memory refused, uint256 paid)
    {
        uint256 before = usdc.balanceOf(h);
        vm.recordLogs();
        refused = as_(h, address(broker), abi.encodeCall(Broker.withdrawFees, (node_, rounds)));
        addTo(withdrawer, withdrawnBy, h, 0);
        if (refused.length > 0) return (refused, 0);
        paid = usdc.balanceOf(h) - before;
        expectEq(amountOf(IFeeShareTicketBroker.FeesWithdrawn.selector), paid, "FeesWithdrawn's amount");
        withdrawnAll += paid;
        addTo(withdrawer, withdrawnBy, h, paid);
    }

    /// `caller` releases `node`'s pots of `rounds`: what the node's payout,
    /// as the Registry gives it now, was paid is its USDC's rise, and
    /// FeePotsReleased's amount.
    function releasePots(address caller, address node_, uint256[] memory rounds)
        internal
        returns (bytes memory refused, uint256 paid)
    {
        address payout = registry.payoutOf(node_);
        uint256 before = usdc.balanceOf(payout);
        uint256 callerBefore = usdc.balanceOf(caller);
        vm.recordLogs();
        refused = as_(caller, address(broker), abi.encodeCall(Broker.releaseFeePots, (node_, rounds)));
        addTo(releasedTo, releasedBy, payout, 0);
        if (refused.length > 0) return (refused, 0);
        paid = usdc.balanceOf(payout) - before;
        expectEq(amountOf(IFeeShareTicketBroker.FeePotsReleased.selector), paid, "FeePotsReleased's amount");
        if (caller != payout) expectEq(usdc.balanceOf(caller), callerBefore, "the caller receives nothing");
        releasedAll += paid;
        addTo(releasedTo, releasedBy, payout, paid);
    }

    /// The amount of the one `topic` event the Broker emitted: the word
    /// after the list of rounds' offset.
    function amountOf(bytes32 topic) internal returns (uint256 amount) {
        Vm.Log[] memory logs = vm.getRecordedLogs();
        uint256 found = 0;
        for (uint256 i = 0; i < logs.length; i++) {
            if (logs[i].emitter != address(broker) || logs[i].topics[0] != topic) continue;
            (, amount) = abi.decode(logs[i].data, (uint256[], uint256));
            found++;
        }
        expectEq(found, 1, "one event");
    }

    function addTo(address[] storage who_, uint256[] storage total, address a, uint256 amount) internal {
        for (uint256 i = 0; i < who_.length; i++) {
            if (who_[i] == a) {
                total[i] += amount;
                return;
            }
        }
        who_.push(a);
        total.push(amount);
    }

    function rememberPot(uint256 round, address node_) internal {
        for (uint256 i = 0; i < potRound.length; i++) {
            if (potRound[i] == round && potNode[i] == node_) return;
        }
        potRound.push(round);
        potNode.push(node_);
    }

    // --- after every step ---------------------------------------------------

    /// R-21: every pot, less the parts withdrawn and the pots released.
    function potsHeld() internal view override returns (uint256 held) {
        for (uint256 i = 0; i < potRound.length; i++) {
            (uint256 pot,) = broker.feePotOf(potRound[i], potNode[i]);
            held += pot;
        }
        return held - withdrawnAll - releasedAll;
    }

    /// No pot pays more than it holds: the parts marked withdrawn, and the
    /// whole pot once released, are at most the pot; and the parts marked
    /// withdrawn are what the withdrawals paid.
    function holdsEverything(string memory where) internal view override {
        super.holdsEverything(where);
        uint256 marked = 0;
        for (uint256 i = 0; i < potRound.length; i++) {
            (uint256 pot, bool released) = broker.feePotOf(potRound[i], potNode[i]);
            uint256 taken = released ? pot : 0;
            for (uint256 j = 0; j < holders.length; j++) {
                (uint256 part, bool withdrawn) = broker.feePartOf(who(holders[j]), potNode[i], potRound[i]);
                if (!withdrawn) continue;
                taken += part;
                marked += part;
            }
            require(taken <= pot, string.concat(where, ": pot of round ", vm.toString(potRound[i]), " overdrawn"));
        }
        expectEq(marked, withdrawnAll, string.concat(where, ": parts marked withdrawn, against USDC paid"));
    }

    // --- after the last step ------------------------------------------------

    function feesPaidTo(address a) internal view override returns (uint256 paid) {
        for (uint256 i = 0; i < withdrawer.length; i++) {
            if (withdrawer[i] == a) paid += withdrawnBy[i];
        }
        for (uint256 i = 0; i < releasedTo.length; i++) {
            if (releasedTo[i] == a) paid += releasedBy[i];
        }
    }

    function checkExpected() internal view override {
        super.checkExpected();
        string memory x = string.concat(path, ".expected");
        string[] memory rounds = vm.parseJsonKeys(vectors, string.concat(x, ".fee_pots_micro_usdc"));
        uint256 listed = 0;
        for (uint256 i = 0; i < rounds.length; i++) {
            string memory p = string.concat(".fee_pots_micro_usdc.", rounds[i]);
            string[] memory ns = vm.parseJsonKeys(vectors, string.concat(x, p));
            for (uint256 j = 0; j < ns.length; j++) {
                (uint256 pot,) = broker.feePotOf(vm.parseUint(rounds[i]), who(ns[j]));
                expectEq(
                    pot, num(x, string.concat(p, ".", ns[j])), string.concat("pot of round ", rounds[i], " ", ns[j])
                );
            }
            listed += ns.length;
        }
        expectEq(listed, potRound.length, "pots of the rounds and nodes redeemed");
        totals(x, ".fees_withdrawn_micro_usdc", withdrawer, withdrawnBy);
        totals(x, ".pots_released_micro_usdc", releasedTo, releasedBy);
    }

    /// Each name the case lists under `field` with its total, and no
    /// address paid that it does not list.
    function totals(string memory x, string memory field, address[] storage paid, uint256[] storage total)
        internal
        view
    {
        string[] memory names = vm.parseJsonKeys(vectors, string.concat(x, field));
        expectEq(names.length, paid.length, string.concat(field, ": names"));
        for (uint256 i = 0; i < names.length; i++) {
            uint256 k = 0;
            while (k < paid.length && paid[k] != who(names[i])) k++;
            require(k < paid.length, string.concat(field, ": ", names[i], " was never paid by a step"));
            expectEq(total[k], num(x, string.concat(field, ".", names[i])), string.concat(field, " ", names[i]));
        }
    }

    // --- the initialisation -------------------------------------------------

    /// A deployment made before the fee share, carried to a split share,
    /// then given the StakeLedger by an upgrade's initialisation call:
    /// until then a node with a share forms no pot, and no one but Upgrades,
    /// once, sets it.
    function test_the_initialisation_runs_once_and_only_by_upgrades() external {
        brokerWithoutFeeShares = true;
        deployRewards();
        address n = who("N");
        register("N");
        expectEq(uint160(broker.stakeLedger()), 0, "no StakeLedger");
        expectDone(as_(n, address(broker), abi.encodeCall(Broker.setFeeShare, (n, ONE / 2))), "N sets half");
        lpt.transfer(who("O"), 13e18);
        expectDone(bondAs(who("O"), n, 13e18), "O bonds");
        expectDone(fund("P", 10 * ONE, address(0), 0), "P funds");
        toRound(2);

        vm.recordLogs();
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket("unset", "P", n, 2, 2 * ONE);
        expectDone(redeem(t, sig, rand), "a ticket with no StakeLedger");
        expectEq(feeSharedEvents(), 0, "FeeShared events");
        (uint256 pot,) = broker.feePotOf(2, n);
        expectEq(pot, 0, "no pot");
        expectEq(usdc.balanceOf(n), ONE, "the whole half paid");

        bytes memory init = abi.encodeCall(Broker.initializeFeeShares, (address(ledger)));
        expectRefused(as_(n, address(broker), init), "NOT_AUTHORIZED", "the node");
        expectRefused(as_(who("U"), address(broker), init), "NOT_AUTHORIZED", "the upgrade key");
        address next = address(new Broker(usdc, registry, clock, params, upgradesAt));
        vm.prank(who("U"));
        uint256 appliesFrom = upgrades.announceUpgrade(address(broker), next, init);
        toRound(appliesFrom);
        vm.prank(who("U"));
        upgrades.applyUpgrade(address(broker));
        require(broker.stakeLedger() == address(ledger), "the apply's call set the StakeLedger");

        expectRefused(as_(address(upgrades), address(broker), init), "ALREADY_INITIALIZED", "Upgrades again");
        expectRefused(as_(n, address(broker), init), "NOT_AUTHORIZED", "the node, once set");
        vm.recordLogs();
        (t, sig, rand) = ticket("set", "P", n, clock.currentRound(), 2 * ONE);
        expectDone(redeem(t, sig, rand), "a ticket with the StakeLedger");
        expectEq(feeSharedEvents(), 1, "FeeShared events");
        (pot,) = broker.feePotOf(clock.currentRound(), n);
        expectEq(pot, ONE / 2, "half the half in the pot");
    }

    /// Set at the proxy's creation, it is refused to every caller after.
    function test_the_initialisation_at_creation_is_not_repeated() external {
        deployRewards();
        require(broker.stakeLedger() == address(ledger), "set at creation");
        bytes memory init = abi.encodeCall(Broker.initializeFeeShares, (who("X")));
        expectRefused(as_(address(upgrades), address(broker), init), "ALREADY_INITIALIZED", "Upgrades");
        expectRefused(as_(who("X"), address(broker), init), "NOT_AUTHORIZED", "anyone else");
    }

    function feeSharedEvents() internal returns (uint256 found) {
        Vm.Log[] memory logs = vm.getRecordedLogs();
        for (uint256 i = 0; i < logs.length; i++) {
            if (logs[i].topics[0] == IFeeShareTicketBroker.FeeShared.selector) found++;
        }
    }

    // --- gas ----------------------------------------------------------------

    /// A redemption in round 2 costs the same gas whether or not N's
    /// operator set a new share in round 2, and whether or not anyone bonded
    /// to N in round 2: at the default share, and at a split share, with
    /// every contract's storage cold, as a new transaction finds it.
    function test_redemption_gas_does_not_depend_on_a_share_or_bond_made_in_its_round() external {
        uint256[2] memory shares = [ONE, ONE / 2];
        for (uint256 k = 0; k < 2; k++) {
            deployRewards();
            address n = who("N");
            register("N");
            if (shares[k] < ONE) {
                expectDone(as_(n, address(broker), abi.encodeCall(Broker.setFeeShare, (n, shares[k]))), "N's share");
            }
            lpt.transfer(who("O"), 13e18);
            lpt.transfer(who("D"), 80e18);
            expectDone(bondAs(who("O"), n, 13e18), "O bonds");
            expectDone(fund("P", 10 * ONE, address(0), 0), "P funds");
            toRound(2);
            uint256 snap = vm.snapshotState();
            uint256 first;
            for (uint256 v = 0; v < 4; v++) {
                vm.revertToState(snap);
                if (v & 1 != 0) {
                    expectDone(as_(n, address(broker), abi.encodeCall(Broker.setFeeShare, (n, ONE / 5))), "a new share");
                }
                if (v & 2 != 0) expectDone(bondAs(who("D"), n, 80e18), "D bonds");
                uint256 g = redemptionGas(n);
                if (v == 0) first = g;
                expectEq(g, first, string.concat("gas at share ", vm.toString(shares[k]), ", case ", vm.toString(v)));
            }
            (uint256 pot,) = broker.feePotOf(2, n);
            require((pot > 0) == (shares[k] < ONE), "a pot only at the split share");
        }
    }

    function redemptionGas(address n) internal returns (uint256) {
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket("gas", "P", n, 2, ONE);
        address[7] memory all =
            [address(broker), address(clock), address(registry), address(params), address(usdc), address(ledger), n];
        for (uint256 i = 0; i < all.length; i++) {
            vm.cool(all[i]);
        }
        vm.cool(address(upgrades));
        expectDone(redeem(t, sig, rand), "the ticket");
        return vm.lastFrameGas().gasTotalUsed;
    }
}
