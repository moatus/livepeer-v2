// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm} from "./Vm.sol";
import {LedgerRunner} from "./LedgerRunner.sol";
import {ITicketBroker} from "../interfaces/ITicketBroker.sol";

/// Runs the shared `ledger` cases of the payments deployment, and every
/// `settlement` case, through the contracts. Every input and every expected
/// number is read from vectors/october-main-text-v9.json.
contract LedgerTest is LedgerRunner {
    function setUp() external {
        loadVectors();
    }

    function test_ledger_demo() external {
        run("ledger-demo");
    }

    function test_ledger_reserve() external {
        run("ledger-reserve");
    }

    function test_ledger_partial() external {
        run("ledger-partial");
    }

    function test_ledger_empty() external {
        run("ledger-empty");
    }

    function test_ledger_replay() external {
        run("ledger-replay");
    }

    function test_ledger_expired() external {
        run("ledger-expired");
    }

    function test_ledger_unregistered() external {
        run("ledger-unregistered");
    }

    function test_ledger_release() external {
        run("ledger-release");
    }

    function test_ledger_payout() external {
        run("ledger-payout");
    }

    /// Every `ledger` case rulebook v9 adds to v8's, found by comparing the
    /// two examples files and read from the loaded examples, each on a fresh
    /// payments deployment: the listing's cases (R-01). The state is put
    /// back after each; a case counts once its last figure is checked.
    function test_ledger_cases_v9_adds() external {
        (string[] memory ids, string[] memory kinds) = casesAdded("october-main-text-v8", "october-main-text-v9");
        uint256 here = 0;
        uint256 n = 0;
        for (uint256 i = 0; i < ids.length; i++) {
            if (!eq(kinds[i], "ledger")) continue;
            here++;
            uint256 fresh = vm.snapshotState();
            run(ids[i]);
            n++;
            require(vm.revertToState(fresh), "the state put back");
        }
        require(here > 0, "v9 adds no ledger case");
        expectEq(n, here, "ledger cases v9 adds, replayed");
    }

    /// R-23: ledger-reserve gives the same numbers after 999 more
    /// registrations, made before its steps.
    function test_ledger_reserve_after_999_registrations() external {
        deploy();
        for (uint256 i = 0; i < 999; i++) {
            vm.prank(address(uint160(0x10000 + i)));
            registry.register();
        }
        steps("ledger-reserve");
    }

    /// Every `settlement` case (R-03, R-04): one payment of its gross, as a
    /// ticket redeemed for N, registered or not as the case says, on a fresh
    /// payments deployment. N's payout gains the node's half, the Broker
    /// holds the network's, and the round counts N's recognized fee; or the
    /// redemption is refused with the case's code. A case counts once its
    /// last figure is checked; the state is put back after each.
    function test_settlement_cases() external {
        string[] memory kinds = abi.decode(vm.parseJson(vectors, ".cases[*].kind"), (string[]));
        uint256 here = 0;
        uint256 n = 0;
        for (uint256 i = 0; i < kinds.length; i++) {
            if (!eq(kinds[i], "settlement")) continue;
            here++;
            uint256 fresh = vm.snapshotState();
            if (settle(string.concat(".cases[", vm.toString(i), "]"))) n++;
            require(vm.revertToState(fresh), "the state put back");
        }
        require(here > 0, "no settlement case");
        expectEq(n, here, "settlement cases, replayed");
    }

    function settle(string memory c) internal returns (bool) {
        deploy();
        string memory id = str(c, ".id");
        address node = who("N");
        if (vm.parseJsonBool(vectors, string.concat(c, ".inputs.payee_registered"))) register("N");
        uint256 gross = num(c, ".inputs.gross_micro_usdc");
        require(fund("P", gross, address(0), 0).length == 0, string.concat(id, ": fund"));
        uint256 round = clock.currentRound();
        (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket(id, "P", node, round, gross);
        bytes memory refused = redeem(t, sig, rand);
        string memory x = string.concat(c, ".expected");
        if (vm.keyExistsJson(vectors, string.concat(x, ".code"))) {
            require(eq(code(refused), str(x, ".code")), string.concat(id, ": refused with ", code(refused)));
            return true;
        }
        require(refused.length == 0, string.concat(id, ": refused with ", code(refused)));
        expectEq(usdc.balanceOf(node), num(x, ".node_micro_usdc"), string.concat(id, ": node"));
        expectEq(broker.networkHeld(), num(x, ".network_micro_usdc"), string.concat(id, ": network"));
        expectEq(broker.feesOf(round, node), num(x, ".recognized_micro_usdc"), string.concat(id, ": recognized"));
        return true;
    }

    /// The payments deployment's cases, each in the examples. That every
    /// ledger case is run somewhere is StakeLedger.t.sol's check.
    function test_every_ledger_case_is_run() external view {
        string[] memory ran = new string[](9);
        ran[0] = "ledger-demo";
        ran[1] = "ledger-reserve";
        ran[2] = "ledger-partial";
        ran[3] = "ledger-empty";
        ran[4] = "ledger-replay";
        ran[5] = "ledger-expired";
        ran[6] = "ledger-unregistered";
        ran[7] = "ledger-release";
        ran[8] = "ledger-payout";
        for (uint256 i = 0; i < ran.length; i++) {
            caseIndex(ran[i]);
        }
    }
}
