// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm} from "./Vm.sol";
import {RewardLedgerRunner} from "./RewardLedgerRunner.sol";
import {OtherExecutor} from "./FullFixture.sol";
import {Claims} from "../src/money/Claims.sol";
import {Buyback} from "../src/money/Buyback.sol";
import {Proxy} from "../src/authority/Proxy.sol";
import {StakeLedger} from "../src/money/StakeLedger.sol";
import {IBuyback} from "../interfaces/IBuyback.sol";
import {IBuybackExecutor} from "../interfaces/IBuybackExecutor.sol";
import {IParameters} from "../interfaces/IParameters.sol";
import {IUpgrades} from "../interfaces/IUpgrades.sol";
import {ITicketBroker} from "../interfaces/ITicketBroker.sol";

/// What is bought and not burned (rulebook R-28), apart from the shared
/// cases Claims.t.sol replays: Claims owes no more than it holds over random
/// walks; only the executor in force for the round hands over, and the LPT
/// stop comes first; and the Buyback learns Claims once, by the proxy's
/// creation or by the upgrade's apply.
contract BoughtTest is RewardLedgerRunner {
    uint256 internal constant ONE = 1_000_000;
    uint256 internal constant ROUNDS = 40;
    uint256 internal constant NODES = 3;
    uint256 internal constant HOLDERS = 2;

    uint256 internal seed;
    uint256 internal draws;
    /// What the walk exercised.
    uint256 internal handOvers;
    uint256 internal boughtClaims;
    uint256 internal boughtMints;
    uint256 internal unpaidBurns;
    uint256 internal partsTaken;
    /// Bought cuts paid at a share mint while the member's cut had changed
    /// since the start of the round; closing burns refused one round before
    /// the window closed, and run, for a round earned under a reward delay
    /// other than the one in force.
    uint256 internal cutsChangedBeforeMint;
    uint256 internal burnsTooEarly;
    uint256 internal burnsUnderAnotherDelay;

    function setUp() external {
        loadVectors("october-main-text-v8");
    }

    // --- the balance identity (R-28, "Claims owes no more than it holds") ----

    /// After every step of a random walk of buys, claims, share mints,
    /// withdrawals of both kinds of part, closing burns and plain transfers
    /// to Claims, Claims' LPT is the unwithdrawn parts of every pot with
    /// their dust, every V(R) not yet divided, N(R) less paid(R) of every
    /// round not yet burned, and the LPT sent to it outside every door
    /// (RewardLedgerRunner.holdsPots); and the supply is the genesis supply
    /// plus what was minted less what was burned.
    function test_bought_walk_seed_1() external {
        walk(1);
    }

    function test_bought_walk_seed_2() external {
        walk(2);
    }

    function test_bought_walk_seed_3() external {
        walk(3);
    }

    function walk(uint256 s) internal {
        seed = s;
        withOtherExecutor = true;
        deployRewards();
        startWalk();
        for (uint256 r = 2; r <= ROUNDS; r++) {
            this.roundOfWalk(r);
        }
        require(
            handOvers > 0 && boughtClaims > 0 && boughtMints > 0 && unpaidBurns > 0 && partsTaken > 0,
            "every kind of step moved bought LPT"
        );
        require(strayed > 0, "LPT sent to Claims outside every door");
        require(cutsChangedBeforeMint > 0, "a member's cut changed between its round and the share mint");
        require(burnsTooEarly > 0 && burnsUnderAnotherDelay > 0, "closing burns at the edge, under a changed delay");
    }

    /// Round 1: the nodes register and set their cuts, the holders bond,
    /// every later round's members are the nodes, and a split counts from
    /// round 8, each of its three values drawn within group 8's range. In
    /// round 2 the reward delay changes, from round 9, to one drawn below
    /// 10 and other than the deployment's, so that the windows of rounds
    /// earned before and after the change close within the walk.
    function startWalk() internal {
        for (uint256 j = 0; j < NODES; j++) {
            register(nodeName(j));
            remember(lptNodes, nodeName(j));
            address n = who(nodeName(j));
            expectDone(as_(n, address(ledger), abi.encodeCall(StakeLedger.setRewardCut, (n, draw(ONE + 1)))), "cut");
        }
        for (uint256 i = 0; i < HOLDERS; i++) {
            remember(holders, holderName(i));
            lpt.transfer(who(holderName(i)), 3000e18);
            for (uint256 j = 0; j < NODES; j++) {
                expectDone(bondAs(who(holderName(i)), who(nodeName(j)), 1 + draw(1000e18)), "bond");
            }
        }
        address[] memory members = new address[](NODES);
        for (uint256 j = 0; j < NODES; j++) {
            members[j] = who(nodeName(j));
        }
        for (uint256 r = 1; r <= ROUNDS; r++) {
            scores.setMembers(r, members);
        }
        uint256[] memory split = new uint256[](3);
        split[0] = draw(ONE);
        split[1] = draw(ONE + 1);
        split[2] = draw(ONE + 1 - split[1]);
        expectDone(as_(who("G"), address(params), abi.encodeCall(IParameters.announce, (8, split))), "the split");
        remember(payers, "P");
        holdsEverything("round 1");
    }

    /// Round 2's change of the reward delay.
    function changeDelay() internal {
        uint256[] memory d = new uint256[](1);
        d[0] = 1 + draw(8);
        if (d[0] >= param("reward_delay_rounds")) d[0]++;
        expectDone(as_(who("G"), address(params), abi.encodeCall(IParameters.announce, (4, d))), "the delay");
    }

    /// The reward delay of earning round `e` (R-12, R-25).
    function delayOf(uint256 e) internal view returns (uint256) {
        return params.valuesAt(4, e)[0];
    }

    /// One round, in a call frame of its own so that the memory its checks
    /// spend is freed: fees for some nodes, perhaps a buy, the claims of
    /// the round whose window opens, perhaps the last round's share mint,
    /// some withdrawals, the closing burn of the round whose window has
    /// just closed, and perhaps LPT sent to Claims by plain transfer.
    function roundOfWalk(uint256 r) external {
        require(msg.sender == address(this), "the walk only");
        toRound(r);
        if (r == 2) changeDelay();
        string memory at = string.concat("round ", vm.toString(r));
        // A node changes its cut, which counts from the next round.
        if (draw(2) == 0) {
            address n = who(nodeName(draw(NODES)));
            expectDone(as_(n, address(ledger), abi.encodeCall(StakeLedger.setRewardCut, (n, draw(ONE + 1)))), "cut");
        }
        for (uint256 j = 0; j < NODES; j++) {
            if (draw(3) == 0) continue;
            uint256 face = 1 + draw(1000e6);
            expectDone(fund("P", face, address(0), 0), "fund");
            (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) =
                ticket(string.concat(at, nodeName(j)), "P", who(nodeName(j)), r, face);
            expectDone(redeem(t, sig, rand), "redeem");
            holdsEverything(string.concat(at, ": a ticket"));
        }
        uint256 held = broker.networkHeld();
        if (held > 0 && draw(4) != 0) {
            (uint256 n0, uint256 v0,,) = claims.boughtOf(r);
            doBuy(1 + draw(held), 1 + draw(500e18));
            (uint256 n1, uint256 v1,,) = claims.boughtOf(r);
            if (n1 + v1 > n0 + v0) handOvers++;
            holdsEverything(string.concat(at, ": a buy"));
        }
        for (uint256 e = 1; e < r; e++) {
            if (r - e == delayOf(e)) claimsOf(e, at);
        }
        if (draw(3) != 0) mintSharesOf(r - 1, at);
        withdrawSome(r, at);
        closingBurns(r, at);
        if (draw(5) == 0) {
            uint256 sent = 1 + draw(10e18);
            lpt.transfer(address(claims), sent);
            strayed += sent;
            holdsEverything(string.concat(at, ": LPT sent to Claims"));
        }
    }

    /// Each node's claim of `e`, most of them, each at a drawn score.
    function claimsOf(uint256 e, string memory at) internal {
        for (uint256 j = 0; j < NODES; j++) {
            if (draw(5) == 0) continue;
            address n = who(nodeName(j));
            (,, uint256 before,) = claims.boughtOf(e);
            expectDone(doClaim(n, n, e, draw(3) == 0 ? draw(ONE + 1) : ONE), "a claim in its window");
            (,, uint256 after_,) = claims.boughtOf(e);
            if (after_ > before) boughtClaims++;
            holdsEverything(string.concat(at, ": a claim"));
        }
    }

    function mintSharesOf(uint256 e, string memory at) internal {
        if (claims.sharesMinted(e)) return;
        (, uint256 v,,) = claims.boughtOf(e);
        if (v > 0) {
            for (uint256 j = 0; j < NODES; j++) {
                address n = who(nodeName(j));
                if (ledger.cutAt(n, e) != ledger.cutAt(n, clock.currentRound())) cutsChangedBeforeMint++;
            }
        }
        expectDone(doMintShares(who("Keeper"), e), "a share mint");
        if (v > 0) boughtMints++;
        holdsEverything(string.concat(at, ": a share mint"));
    }

    /// The closing burn of each round not yet burned whose window closes
    /// this round or closed before, and of the round whose window closes
    /// next round, which the runner holds to CLAIM_TOO_EARLY.
    function closingBurns(uint256 r, string memory at) internal {
        for (uint256 e = 1; e < r; e++) {
            (uint256 n,, uint256 paid, bool burned) = claims.boughtOf(e);
            if (burned || r < e + delayOf(e) + 21) continue;
            bytes memory refused = doBurnUnpaid(who("K"), e);
            if (refused.length > 0) {
                burnsTooEarly++;
                continue;
            }
            if (n > paid) unpaidBurns++;
            if (delayOf(e) != delayOf(r)) burnsUnderAnotherDelay++;
            holdsEverything(string.concat(at, ": a closing burn"));
        }
    }

    /// A holder takes its parts of a node's pots of a few past rounds, of
    /// either kind; a round not claimed or minted, or taken already, is
    /// refused, and the runner checks a refusal moves nothing.
    function withdrawSome(uint256 r, string memory at) internal {
        for (uint256 k = 0; k < 2; k++) {
            address h = who(holderName(draw(HOLDERS)));
            address n = who(nodeName(draw(NODES)));
            uint256[] memory rounds = new uint256[](1);
            rounds[0] = 1 + draw(r);
            uint256 before = lpt.balanceOf(h);
            if (draw(2) == 0) doWithdraw(h, n, rounds);
            else doWithdrawValidator(h, n, rounds);
            if (lpt.balanceOf(h) > before) partsTaken++;
            holdsEverything(string.concat(at, ": a withdrawal"));
        }
    }

    function draw(uint256 n) internal returns (uint256) {
        draws++;
        return uint256(keccak256(abi.encode(seed, draws))) % n;
    }

    function nodeName(uint256 j) internal pure returns (string memory) {
        return string.concat("Node ", vm.toString(j));
    }

    function holderName(uint256 i) internal pure returns (string memory) {
        return string.concat("Holder ", vm.toString(i));
    }

    // --- the Buyback's own buy (R-16 rule 7, R-28 rule 2) -------------------

    /// ledger-bought-split's buy made by the deployment's Buyback, not the
    /// test executor: the pool seeded as buyback-walk seeds it and observed
    /// an interval before, the split of that case announced in round 1, and
    /// in round 8 its fees redeemed, whose network share the buy spends. The
    /// buy gets the case's LPT, burns its share, the supply falling by it,
    /// and hands the rest over in the same transaction: N(8) and V(8) are
    /// the case's, and the treasury gains the rest.
    function test_the_buyback_hands_over_what_it_does_not_burn() external {
        deploySystem();
        string memory split = string.concat(".cases[", vm.toString(caseIndex("ledger-bought-split")), "]");
        string memory walkSeed = stepOf("buyback-walk", "seed");
        string memory splitStep = string.concat(split, ".inputs.steps[14]");
        require(eq(str(splitStep, ".action"), "announce") && num(splitStep, ".group") == 8, "the case's split");
        expectDone(announceStep(splitStep), "the split");

        usdc.mint(address(pool), num(walkSeed, ".usdc_micro_usdc"));
        lpt.transfer(address(pool), num(walkSeed, ".lpt_wei"));
        pool.mint(address(this));
        expectDone(as_(who("Anyone"), address(buyback), abi.encodeCall(IBuybackExecutor.poke, ())), "poke");
        toRound(8);
        vm.warp(block.timestamp + param("buyback_twap_seconds"));
        register("N");
        uint256 fees = num(split, ".expected.total_fees_micro_usdc.8");
        expectDone(fund("P", fees, address(0), 0), "fund");
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket("fees", "P", who("N"), 8, fees);
        expectDone(redeem(t, sig, rand), "the round's fees");

        uint256 supply = lpt.totalSupply();
        uint256 kept = lpt.balanceOf(treasuryAddress());
        vm.prank(who("Anyone"));
        (, uint256 bought, uint256 burned) = buyback.buy();
        expectEq(bought, lptOf("ledger-bought-split"), "the case's LPT, bought");
        expectEq(supply - lpt.totalSupply(), burned, "the supply falls by what the buy burned");
        expectEq(lpt.balanceOf(address(buyback)), 0, "the Buyback keeps nothing");
        (uint256 n, uint256 v,,) = claims.boughtOf(8);
        expectEq(n, num(split, ".expected.bought_wei.8.nodes_wei"), "N(8)");
        expectEq(v, num(split, ".expected.bought_wei.8.validators_wei"), "V(8)");
        expectEq(lpt.balanceOf(address(claims)), n + v, "Claims holds N(8) and V(8)");
        expectEq(lpt.balanceOf(treasuryAddress()) - kept, bought - burned - n - v, "the treasury's amount");
    }

    /// The first step of case `id` whose action is `action`.
    function stepOf(string memory id, string memory action) internal view returns (string memory) {
        string memory steps = string.concat(".cases[", vm.toString(caseIndex(id)), "].inputs.steps");
        for (uint256 i = 0;; i++) {
            string memory s = string.concat(steps, "[", vm.toString(i), "]");
            if (eq(str(s, ".action"), action)) return s;
        }
        revert(string.concat("no ", action, " step"));
    }

    // --- only the round's executor hands over, and the stop comes first ------

    /// On the system the demo deploys, the Buyback is the executor: an
    /// address holding LPT and approving Claims is refused NOT_AUTHORIZED,
    /// and under the LPT stop STOPPED, as is a closing burn that would be
    /// refused for round 0 or as too early. Once group 10 names another
    /// executor, the Buyback is refused and the other is credited; before
    /// that round, the reverse.
    function test_only_the_rounds_executor_hands_over() external {
        deploySystem();
        uint256 amount = lptOf("ledger-bought-split");
        address h = who("H");
        lpt.transfer(h, amount);
        vm.prank(h);
        lpt.approve(address(claims), amount);
        bytes memory credit = abi.encodeCall(Claims.creditBought, (amount));
        expectRefused(as_(h, address(claims), credit), "NOT_AUTHORIZED", "an address that is not the executor");

        vm.prank(who("S"));
        upgrades.setStop(IUpgrades.Side.LPT);
        expectRefused(as_(h, address(claims), credit), "STOPPED", "not the executor, under the LPT stop");
        expectRefused(
            as_(h, address(claims), abi.encodeCall(Claims.burnUnpaid, (0))), "STOPPED", "round 0, under the stop"
        );
        expectRefused(
            as_(h, address(claims), abi.encodeCall(Claims.burnUnpaid, (clock.currentRound()))),
            "STOPPED",
            "too early, under the stop"
        );
        vm.prank(who("U"));
        upgrades.liftStop(IUpgrades.Side.LPT);
        expectEq(lpt.balanceOf(address(claims)), 0, "nothing taken");

        OtherExecutor other = new OtherExecutor(broker, params, clock);
        uint256[] memory named = new uint256[](1);
        named[0] = uint256(uint160(address(other)));
        vm.prank(who("G"));
        uint256 from = params.announce(10, named);
        toRound(from - 1);
        expectRefused(handOver(address(other), amount), "NOT_AUTHORIZED", "the next executor, before its round");
        expectDone(handOver(address(buyback), amount), "the Buyback, in its last round");
        toRound(from);
        expectRefused(handOver(address(buyback), amount), "NOT_AUTHORIZED", "the deployment's Buyback, replaced");
        expectDone(handOver(address(other), amount), "the executor group 10 names");
        (uint256 n, uint256 v,,) = claims.boughtOf(from);
        require(n + v > 0 || amount == 0, "the round's executor credited");
    }

    /// `executor` hands `amount` to Claims, holding it and approving it.
    function handOver(address executor_, uint256 amount) internal returns (bytes memory) {
        lpt.transfer(executor_, amount);
        vm.prank(executor_);
        lpt.approve(address(claims), amount);
        return as_(executor_, address(claims), abi.encodeCall(Claims.creditBought, (amount)));
    }

    /// The LPT the first buy step of case `id` gets.
    function lptOf(string memory id) internal view returns (uint256) {
        return num(stepOf(id, "buy"), ".lpt_wei");
    }

    // --- the Buyback learns Claims once (R-27, R-28) -------------------------

    /// Created with the call, the proxy knows Claims; nobody may set it
    /// again, the upgrade contract included, and a proxy created with the
    /// call naming address 0 is not created.
    function test_claims_set_at_the_proxys_creation() external {
        deploySystem();
        require(buyback.claims() == address(claims), "set at creation");
        bytes memory init = abi.encodeCall(Buyback.initializeClaims, (address(claims)));
        expectRefused(as_(address(upgrades), address(buyback), init), "NOT_AUTHORIZED", "the upgrade contract");
        expectRefused(as_(who("X"), address(buyback), init), "NOT_AUTHORIZED", "anyone else");

        try new Proxy(
            implementationOf(address(buyback)),
            address(upgrades),
            abi.encodeCall(Buyback.initializeClaims, (address(0)))
        ) returns (
            Proxy
        ) {
            revert("a proxy created with Claims as address 0");
        } catch (bytes memory ret) {
            require(bytes4(ret) == IBuyback.NOT_AUTHORIZED.selector, "creation with 0: NOT_AUTHORIZED");
        }
    }

    /// A Buyback proxy made without the call, as one deployed before this
    /// code: nobody sets Claims directly, the upgrade key included; an apply
    /// whose call names address 0 is refused; the apply with the call sets
    /// it; and a second apply with the call is refused.
    function test_claims_set_by_the_upgrades_apply() external {
        buybackWithoutClaims = true;
        deploySystem();
        require(buyback.claims() == address(0), "unset");
        bytes memory init = abi.encodeCall(Buyback.initializeClaims, (address(claims)));
        expectRefused(as_(who("X"), address(buyback), init), "NOT_AUTHORIZED", "anyone");
        expectRefused(as_(who("U"), address(buyback), init), "NOT_AUTHORIZED", "the upgrade key");

        address next = implementationOf(address(buyback));
        expectRefused(applyWith(next, abi.encodeCall(Buyback.initializeClaims, (address(0)))), "NOT_AUTHORIZED", "0");
        require(buyback.claims() == address(0), "still unset");
        expectDone(applyWith(next, init), "the apply with the call");
        require(buyback.claims() == address(claims), "set by the apply");
        expectRefused(applyWith(next, init), "NOT_AUTHORIZED", "a second apply with the call");
        expectRefused(as_(who("X"), address(buyback), init), "NOT_AUTHORIZED", "anyone, once set");
    }

    /// Announces replacing the Buyback's code with `next`, running `data`,
    /// and applies it once the notice has passed. The apply's revert data.
    function applyWith(address next, bytes memory data) internal returns (bytes memory) {
        vm.prank(who("U"));
        uint256 from = upgrades.announceUpgrade(address(buyback), next, data);
        toRound(from);
        return as_(who("U"), address(upgrades), abi.encodeCall(IUpgrades.applyUpgrade, (address(buyback))));
    }

    function implementationOf(address proxy) internal view returns (address) {
        return
            address(
                uint160(uint256(vm.load(proxy, 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc)))
            );
    }
}
