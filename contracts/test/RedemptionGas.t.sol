// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm} from "./Vm.sol";
import {RewardsFixture} from "./RewardsFixture.sol";
import {Broker} from "../src/money/Broker.sol";
import {ITicketBroker} from "../interfaces/ITicketBroker.sol";

/// A node sizes a redemption's gas limit by estimating it, with no margin,
/// and drops a ticket whose redemption reverts. A redemption estimated in
/// one round may be mined in the next, where it is the round's first. So
/// the gas a redemption needs must not depend on whether it is the round's
/// first, the node's first in the round, or a later one: the least gas
/// limit it succeeds with is the same in the three cases, to the unit.
contract RedemptionGasTest is RewardsFixture {
    uint256 private constant ONE = 1_000_000;
    uint256 private constant FACE = 1000e6;

    function setUp() external {
        loadVectors("october-main-text-v8");
    }

    /// Each call from this test runs as its own transaction, as on a
    /// chain: a slot's cost depends on its value when the transaction
    /// starts.
    /// forge-config: default.isolate = true
    function test_a_redemption_needs_the_same_gas_whether_or_not_it_is_its_rounds_first() external {
        sameGasInEachCase(false);
    }

    /// As above, for a node whose fee share is in force, so each
    /// redemption also adds to the node's pot for the round.
    /// forge-config: default.isolate = true
    function test_with_a_fee_share_in_force_too() external {
        sameGasInEachCase(true);
    }

    /// A change of the fee split, announced with the values already in
    /// force, starts to count at a round start: a redemption sized in the
    /// round before it counts still fits when mined as the first of the
    /// round it counts in. The first change, read from the deployment's
    /// values until it counts, and a second.
    /// forge-config: default.isolate = true
    function test_a_fee_split_starting_to_count_does_not_raise_the_gas() external {
        deployRewards();
        register("N");
        register("M");
        expectDone(fund("P", 100 * FACE, address(0), 0), "P funds");
        sizedBeforeAChangeCounts();
        sizedBeforeAChangeCounts();
    }

    function sizedBeforeAChangeCounts() private {
        uint256[] memory same = new uint256[](2);
        (same[0], same[1]) = (ONE / 2, ONE / 2);
        vm.prank(who("G"));
        uint256 from = params.announce(1, same);
        toRound(from - 1);
        expectDone(redeemNew("N's earlier", "N"), "N's earlier ticket");
        expectDone(redeemNew("M's earlier", "M"), "M's earlier ticket");
        address n = who("N");
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket("measured", "P", n, from - 1, FACE);
        bytes memory data = abi.encodeCall(Broker.redeemWinningTicket, (t, sig, rand));
        uint256 sized = leastGas(n, data);

        toRound(from);
        expectEq(broker.totalFees(from), 0, "nothing yet in the round the change counts in");
        vm.prank(n);
        (bool ok,) = address(broker).call{gas: sized}(data);
        require(ok, string.concat("the redemption ran out of its estimated ", vm.toString(sized), " gas"));
        expectEq(broker.feesOf(from, n), FACE, "N's fee counted in the round the change counts in");
    }

    function sameGasInEachCase(bool share) private {
        prepare(share);
        address n = who("N");
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket("measured", "P", n, 2, FACE);
        bytes memory data = abi.encodeCall(Broker.redeemWinningTicket, (t, sig, rand));

        uint256 s = vm.snapshotState();
        expectEq(broker.totalFees(2), 0, "nothing yet in round 2");
        uint256 first = leastGas(n, data);

        expectDone(redeemNew("M's", "M"), "M's ticket");
        expectEq(broker.feesOf(2, n), 0, "N has nothing yet in round 2");
        uint256 nodeFirst = leastGas(n, data);
        require(vm.revertToState(s), "revert");

        expectDone(redeemNew("N's earlier", "N"), "N's earlier ticket");
        (uint256 pot,) = broker.feePotOf(2, n);
        require((pot > 0) == share, "a pot only with a share");
        uint256 later = leastGas(n, data);

        string memory got = string.concat(
            "least gas: round's first ",
            vm.toString(first),
            ", node's first ",
            vm.toString(nodeFirst),
            ", later ",
            vm.toString(later)
        );
        require(first == later && nodeFirst == later, got);

        // Sized in round 2 as a later redemption, mined in round 3 as the
        // round's first.
        toRound(3);
        expectEq(broker.totalFees(3), 0, "nothing yet in round 3");
        vm.prank(n);
        (bool ok,) = address(broker).call{gas: later}(data);
        require(ok, string.concat("the redemption ran out of its estimated ", vm.toString(later), " gas"));
        expectEq(broker.feesOf(3, n), FACE, "N's fee counted in round 3");
    }

    /// A rewards deployment in round 2: N and M registered, M with a
    /// split share from round 2 when `share`, N too, P funded for many
    /// tickets, and one ticket each redeemed in round 1, so that neither
    /// payout's USDC balance is written from 0 in round 2.
    function prepare(bool share) private {
        deployRewards();
        register("N");
        register("M");
        if (share) {
            for (uint256 i = 0; i < 2; i++) {
                address node = who(i == 0 ? "N" : "M");
                expectDone(as_(node, address(broker), abi.encodeCall(Broker.setFeeShare, (node, ONE / 2))), "share");
            }
        }
        expectDone(fund("P", 100 * FACE, address(0), 0), "P funds");
        expectDone(redeemNew("N's round 1", "N"), "N's round 1 ticket");
        expectDone(redeemNew("M's round 1", "M"), "M's round 1 ticket");
        toRound(2);
    }

    function redeemNew(string memory id, string memory node) private returns (bytes memory) {
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) =
            ticket(id, "P", who(node), clock.currentRound(), FACE);
        return redeem(t, sig, rand);
    }

    /// The least gas with which `n`'s call of `data` succeeds now, found by
    /// bisection, each try undone.
    function leastGas(address n, bytes memory data) private returns (uint256 lo) {
        uint256 hi = 1_000_000;
        lo = 21_000;
        while (lo < hi) {
            uint256 mid = (lo + hi) / 2;
            uint256 s = vm.snapshotState();
            vm.prank(n);
            (bool ok,) = address(broker).call{gas: mid}(data);
            require(vm.revertToState(s), "revert");
            if (ok) hi = mid;
            else lo = mid + 1;
        }
    }
}
