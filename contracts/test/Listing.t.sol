// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm, Vm} from "./Vm.sol";
import {RewardsFixture} from "./RewardsFixture.sol";
import {RegistryWithoutListing} from "./RegistryWithoutListing.sol";
import {Registry} from "../src/authority/Registry.sol";
import {Claims} from "../src/money/Claims.sol";
import {IRegistry} from "../interfaces/IRegistry.sol";
import {IUpgrades} from "../interfaces/IUpgrades.sol";
import {ITicketBroker} from "../interfaces/ITicketBroker.sol";

/// A node's service URI and the listing (rulebook R-01) where no shared case
/// reaches: a clear in the middle and at the end of the listing, a clear
/// refused, the event, no stop refusing the call, an LPT claim after a
/// clear, gas that does not grow with the listing, and an upgrade in place
/// from the Registry's code before the listing (R-27). The shared cases ledger-listing,
/// ledger-listing-clear and ledger-listing-refused run in Ledger.t.sol.
contract ListingTest is RewardsFixture {
    bytes32 internal constant IMPLEMENTATION = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;

    function setUp() external {
        loadVectors();
    }

    function publish(string memory node, string memory uri) internal {
        bytes memory ret = as_(who(node), address(registry), abi.encodeCall(IRegistry.setServiceURI, (who(node), uri)));
        require(ret.length == 0, string.concat(node, " publishing: refused with ", code(ret)));
    }

    /// The walk from the first node through each next, bounded by the size,
    /// as the names given; and the size.
    function expectWalk(string[] memory names, string memory what) internal view {
        expectEq(registry.getTranscoderPoolSize(), names.length, string.concat(what, ": size"));
        address at = registry.getFirstTranscoderInPool();
        for (uint256 i = 0; i < names.length; i++) {
            require(at == who(names[i]), string.concat(what, ": entry ", vm.toString(i), " is not ", names[i]));
            at = registry.getNextTranscoderInPool(at);
        }
        require(at == address(0), string.concat(what, ": the walk goes past the size"));
    }

    function list(string memory a) internal pure returns (string[] memory l) {
        l = new string[](1);
        l[0] = a;
    }

    function list(string memory a, string memory b) internal pure returns (string[] memory l) {
        l = new string[](2);
        (l[0], l[1]) = (a, b);
    }

    function list(string memory a, string memory b, string memory c) internal pure returns (string[] memory l) {
        l = new string[](3);
        (l[0], l[1], l[2]) = (a, b, c);
    }

    // --- the listing ------------------------------------------------------

    /// A clear in the middle joins its neighbours, and one at the end moves
    /// the end, so the next publication follows the new last node. A node
    /// cleared, or never listed, has no next; an empty listing has no first.
    function test_a_clear_anywhere_keeps_the_walk() external {
        deploy();
        register("A");
        register("B");
        register("C");
        register("D");
        publish("A", "a");
        publish("B", "b");
        publish("C", "c");
        publish("B", "");
        expectWalk(list("A", "C"), "B cleared in the middle");
        require(registry.getNextTranscoderInPool(who("B")) == address(0), "a cleared node has no next");
        require(registry.getNextTranscoderInPool(who("D")) == address(0), "a node never listed has no next");
        publish("C", "");
        expectWalk(list("A"), "C cleared at the end");
        publish("D", "d");
        expectWalk(list("A", "D"), "D after the new end");
        publish("A", "");
        publish("D", "");
        expectWalk(new string[](0), "everyone cleared");
        require(registry.getFirstTranscoderInPool() == address(0), "an empty listing has no first");
        publish("C", "c2");
        expectWalk(list("C"), "C published again into an empty listing");
        require(eq(registry.getServiceURI(who("C")), "c2"), "C's new service URI");
        require(bytes(registry.getServiceURI(who("A"))).length == 0, "a cleared service URI reads empty");
    }

    /// A clear is refused as a publication is: Y clearing A's service URI
    /// with NOT_AUTHORIZED, U, never registered, clearing its own with
    /// NOT_REGISTERED, and K, proposed as A's key and not yet accepted, with
    /// NOT_AUTHORIZED; A stays listed with its service URI.
    function test_a_clear_is_refused_as_a_publication_is() external {
        deploy();
        register("A");
        publish("A", "a");
        bytes memory byY = as_(who("Y"), address(registry), abi.encodeCall(IRegistry.setServiceURI, (who("A"), "")));
        expectRefused(byY, "NOT_AUTHORIZED", "Y clearing A's");
        bytes memory byU = as_(who("U"), address(registry), abi.encodeCall(IRegistry.setServiceURI, (who("U"), "")));
        expectRefused(byU, "NOT_REGISTERED", "U clearing its own");
        expectWalk(list("A"), "A still listed");
        require(eq(registry.getServiceURI(who("A")), "a"), "A's service URI kept");
        // A key proposed and not yet accepted is not the operator key.
        bytes memory propose =
            as_(who("A"), address(registry), abi.encodeCall(IRegistry.setOperator, (who("A"), who("K"))));
        require(propose.length == 0, string.concat("A proposing K: refused with ", code(propose)));
        bytes memory byK = as_(who("K"), address(registry), abi.encodeCall(IRegistry.setServiceURI, (who("A"), "")));
        expectRefused(byK, "NOT_AUTHORIZED", "K, proposed and not accepted, clearing A's");
        expectWalk(list("A"), "A still listed after K's clear");
        require(eq(registry.getServiceURI(who("A")), "a"), "A's service URI kept after K's clear");
    }

    /// One event for each publication, change and clear, naming the node
    /// and the string, a clear of an empty one included.
    function test_each_set_and_clear_emits_the_event() external {
        deploy();
        register("A");
        string[4] memory uris = ["a", "a2", "", ""];
        for (uint256 i = 0; i < uris.length; i++) {
            vm.recordLogs();
            publish("A", uris[i]);
            Vm.Log[] memory logs = vm.getRecordedLogs();
            expectEq(logs.length, 1, string.concat("events of set ", vm.toString(i)));
            require(logs[0].emitter == address(registry), "emitted by the Registry");
            require(logs[0].topics[0] == IRegistry.ServiceURISet.selector, "ServiceURISet");
            require(logs[0].topics[1] == bytes32(uint256(uint160(who("A")))), "naming the node");
            require(eq(abi.decode(logs[0].data, (string)), uris[i]), "naming the string");
        }
    }

    /// No stop refuses a publication, a change or a clear (R-27): with both
    /// sides stopped, each takes effect.
    function test_no_stop_refuses_the_service_uri() external {
        deploySystem();
        register("A");
        register("B");
        vm.prank(who("S"));
        upgrades.setStop(IUpgrades.Side.BOTH);
        require(upgrades.stopped(IUpgrades.Side.USDC) && upgrades.stopped(IUpgrades.Side.LPT), "both sides stopped");
        publish("A", "a");
        publish("B", "b");
        publish("A", "a2");
        publish("B", "");
        expectWalk(list("A"), "under the stop");
    }

    /// The payment of LPT after a clear (R-01): N and M, each with 100 LPT
    /// bonded behind it, a cut of 200,000 and one ticket's fee in round 2,
    /// claim round 2; N published and cleared before, M never published,
    /// and each is paid the same.
    function test_a_cleared_node_claims_as_one_never_listed() external {
        deployRewards();
        expectDone(fund("P", 2_000_000, address(0), 0), "fund");
        string[2] memory names = ["N", "M"];
        for (uint256 i = 0; i < 2; i++) {
            address n = who(names[i]);
            address h = who(string.concat("holder of ", names[i]));
            register(names[i]);
            vm.prank(n);
            ledger.setRewardCut(n, 200_000);
            lpt.transfer(h, 100e18);
            expectDone(bondAs(h, n, 100e18), "bond");
        }
        publish("N", "n");
        publish("N", "");
        toRound(2);
        for (uint256 i = 0; i < 2; i++) {
            (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) =
                ticket(names[i], "P", who(names[i]), 2, 1_000_000);
            expectDone(redeem(t, sig, rand), string.concat("a ticket to ", names[i]));
        }
        toRound(9);
        expectDone(as_(who("N"), address(claims), abi.encodeCall(Claims.claim, (who("N"), 2))), "N's claim");
        expectDone(as_(who("M"), address(claims), abi.encodeCall(Claims.claim, (who("M"), 2))), "M's claim");
        require(lpt.balanceOf(who("N")) > 0, "the claim paid");
        expectEq(lpt.balanceOf(who("N")), lpt.balanceOf(who("M")), "N paid as M");
        expectEq(usdc.balanceOf(who("N")), usdc.balanceOf(who("M")), "N's ticket paid as M's");
    }

    // --- gas ----------------------------------------------------------------

    /// Each listing call costs the same with 999 nodes listed ahead as with
    /// two: nothing loops over the listing.
    function test_gas_does_not_grow_with_the_listing() external {
        uint256[] memory few = this.gasOfEachListingCall(2);
        uint256[] memory many = this.gasOfEachListingCall(999);
        for (uint256 i = 0; i < few.length; i++) {
            expectEq(many[i], few[i], string.concat("gas of listing call ", vm.toString(i)));
        }
    }

    /// On a fresh deployment with `ahead` nodes listed first: A, B and C
    /// publish; B changes, clears in the middle and publishes again; and a
    /// walk step and the size are read. Each call is measured cold, in a
    /// call frame of its own, so the test's memory adds nothing to it.
    function gasOfEachListingCall(uint256 ahead) external returns (uint256[] memory g) {
        require(msg.sender == address(this), "the test only");
        deploy();
        // The last of them is the same address whatever their number.
        for (uint256 i = ahead; i > 0; i--) {
            address n = address(uint160(0x10000 + i));
            vm.prank(n);
            registry.register();
            vm.prank(n);
            registry.setServiceURI(n, "https://ahead.example:8935");
        }
        register("A");
        register("B");
        register("C");
        g = new uint256[](8);
        g[0] = measured(who("A"), abi.encodeCall(IRegistry.setServiceURI, (who("A"), "https://a.example:8935")));
        g[1] = measured(who("B"), abi.encodeCall(IRegistry.setServiceURI, (who("B"), "https://b.example:8935")));
        g[2] = measured(who("C"), abi.encodeCall(IRegistry.setServiceURI, (who("C"), "https://c.example:8935")));
        g[3] = measured(who("B"), abi.encodeCall(IRegistry.setServiceURI, (who("B"), "https://b2.example:8935")));
        g[4] = measured(who("B"), abi.encodeCall(IRegistry.setServiceURI, (who("B"), "")));
        g[5] = measured(who("B"), abi.encodeCall(IRegistry.setServiceURI, (who("B"), "https://b.example:8935")));
        g[6] = measured(who("A"), abi.encodeCall(IRegistry.getNextTranscoderInPool, (who("A"))));
        g[7] = measured(who("A"), abi.encodeCall(IRegistry.getTranscoderPoolSize, ()));
    }

    function measured(address caller, bytes memory data) internal returns (uint256 used) {
        address code_ = address(uint160(uint256(vm.load(address(registry), IMPLEMENTATION))));
        vm.cool(address(registry));
        vm.cool(code_);
        vm.prank(caller);
        uint256 before = gasleft();
        (bool ok,) = address(registry).call(data);
        used = before - gasleft();
        require(ok, "a measured call refused");
    }

    // --- an upgrade in place ------------------------------------------------

    /// The Registry's code is replaced, after the notice, by its code before
    /// the listing; under it N registers, sets its payout and rotates its
    /// key, and M registers with a key proposed. The Registry's code is put
    /// back the same way: registration, payout, operator key and proposal
    /// read as they were, the listing is empty and every service URI too,
    /// a ticket to N pays its payout, and N's new key publishes, its old
    /// one is refused.
    function test_an_upgrade_keeps_the_nodes_and_starts_an_empty_listing() external {
        deploy();
        address proxy = address(registry);
        address current = address(uint160(uint256(vm.load(proxy, IMPLEMENTATION))));
        upgradeTo(address(new RegistryWithoutListing(clock, address(broker))));

        register("N");
        register("M");
        expectDone(setPayout("N", who("W")), "N's payout");
        expectDone(setOperatorAs(who("N"), who("N"), who("K")), "N proposes K");
        expectDone(acceptOperatorAs(who("K"), who("N")), "K accepts");
        expectDone(setOperatorAs(who("M"), who("M"), who("J")), "M proposes J");

        upgradeTo(current);
        require(registry.isRegistered(who("N")) && registry.isRegistered(who("M")), "both still registered");
        require(registry.isActiveTranscoder(who("N")) && !registry.isRegistered(who("X")), "active, and only nodes");
        require(registry.payoutOf(who("N")) == who("W") && registry.payoutOf(who("M")) == who("M"), "payouts kept");
        require(registry.operatorOf(who("N")) == who("K") && registry.operatorOf(who("M")) == who("M"), "keys kept");
        require(registry.proposedOperatorOf(who("M")) == who("J"), "M's proposal kept");
        expectWalk(new string[](0), "after the upgrade");
        require(bytes(registry.getServiceURI(who("N"))).length == 0, "no service URI");

        expectDone(fund("P", 1_000_000, address(0), 0), "fund");
        uint256 round = clock.currentRound();
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket("t1", "P", who("N"), round, 10_001);
        expectDone(redeem(t, sig, rand), "a ticket to N");
        expectEq(usdc.balanceOf(who("W")), 5_000, "N's half at its payout");

        bytes memory old = as_(who("N"), proxy, abi.encodeCall(IRegistry.setServiceURI, (who("N"), "n")));
        expectRefused(old, "NOT_AUTHORIZED", "N's own key, rotated out");
        expectDone(as_(who("K"), proxy, abi.encodeCall(IRegistry.setServiceURI, (who("N"), "n"))), "K publishes");
        expectWalk(list("N"), "N listed");
    }

    function upgradeTo(address code_) internal {
        vm.prank(who("U"));
        uint256 appliesFrom = upgrades.announceUpgrade(address(registry), code_, "");
        toRound(appliesFrom);
        vm.prank(who("U"));
        upgrades.applyUpgrade(address(registry));
        require(vm.load(address(registry), IMPLEMENTATION) == bytes32(uint256(uint160(code_))), "the code in force");
    }
}
