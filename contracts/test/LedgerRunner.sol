// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm} from "./Vm.sol";
import {PaymentsFixture} from "./PaymentsFixture.sol";
import {ITicketBroker} from "../interfaces/ITicketBroker.sol";
import {IRegistry} from "../interfaces/IRegistry.sol";

/// Runs a shared `ledger` case through the contracts: its steps in order,
/// a holding check after each, then every expected figure. Every input and
/// expected number is read from the examples file. A profile that adds
/// steps extends `act`, `holdsEverything` and `checkExpected`.
abstract contract LedgerRunner is PaymentsFixture {
    string internal path;
    string[] internal payers;
    string[] internal nodes;
    string[] internal refusedSteps;
    string[] internal refusedCodes;
    /// Each observe step: its number, the two fields the case states for
    /// it, and the two values the contracts showed.
    string[] internal observedSteps;
    string[] internal observedFieldA;
    string[] internal observedFieldB;
    uint256[] internal observedA;
    uint256[] internal observedB;
    /// Each name a set_service_uri step named as its node.
    string[] internal publishers;

    function run(string memory id) internal {
        deploy();
        steps(id);
    }

    /// Runs a case's steps on the current deployment, then checks every
    /// expected figure.
    function steps(string memory id) internal {
        path = string.concat(".cases[", vm.toString(caseIndex(id)), "]");
        for (uint256 i = 0;; i++) {
            string memory s = string.concat(path, ".inputs.steps[", vm.toString(i), "]");
            if (!vm.keyExistsJson(vectors, s)) break;
            this.runStep(s, string.concat(id, " step ", vm.toString(i + 1)));
        }
        checkExpected();
    }

    /// One step and the holding check after it, in a call frame of its own,
    /// so the memory spent reading the examples is freed after each step.
    function runStep(string memory s, string memory where) external {
        require(msg.sender == address(this), "the runner only");
        step(s, str(s, ".action"));
        holdsEverything(where);
    }

    function step(string memory s, string memory action) internal {
        toRound(num(s, ".round"));
        bytes memory refused = act(s, action);
        if (refused.length > 0) {
            refusedSteps.push(str(s, ".step"));
            refusedCodes.push(code(refused));
        }
    }

    /// Takes one step. Returns the revert data, empty when it took effect.
    function act(string memory s, string memory action) internal virtual returns (bytes memory refused) {
        if (eq(action, "register")) {
            register(str(s, ".node"));
        } else if (eq(action, "fund")) {
            string memory payer = str(s, ".payer");
            uint256 mark = num(s, ".earmark_micro_usdc");
            address node = address(0);
            if (mark > 0) {
                node = who(str(s, ".node"));
                remember(nodes, str(s, ".node"));
            }
            remember(payers, payer);
            refused = fund(payer, num(s, ".deposit_micro_usdc"), node, mark);
        } else if (eq(action, "redeem")) {
            (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) = ticket(
                str(s, ".ticket"),
                str(s, ".payer"),
                who(str(s, ".node")),
                num(s, ".created_round"),
                num(s, ".face_micro_usdc")
            );
            refused = redeem(t, sig, rand);
        } else if (eq(action, "set_payout")) {
            refused = setPayoutAs(callerOr(s), who(str(s, ".node")), named(str(s, ".payout")));
        } else if (eq(action, "set_operator")) {
            refused = setOperatorAs(callerOr(s), who(str(s, ".node")), named(str(s, ".next")));
        } else if (eq(action, "accept_operator")) {
            refused = acceptOperatorAs(who(str(s, ".caller")), who(str(s, ".node")));
        } else if (eq(action, "set_service_uri")) {
            remember(publishers, str(s, ".node"));
            refused = as_(
                callerOr(s),
                address(registry),
                abi.encodeCall(IRegistry.setServiceURI, (who(str(s, ".node")), str(s, ".uri")))
            );
        } else if (eq(action, "observe_listing")) {
            observeListing(s);
        } else if (eq(action, "request_release")) {
            refused = requestRelease(str(s, ".payer"), optionalNode(s), num(s, ".amount_micro_usdc"));
        } else if (eq(action, "release")) {
            refused = release(str(s, ".payer"), optionalNode(s));
        } else if (eq(action, "observe")) {
            address payer = who(str(s, ".payer"));
            (ITicketBroker.Sender memory shown,) = broker.getSenderInfo(payer);
            observed(
                s,
                ".deposit_micro_usdc",
                shown.deposit,
                ".claimable_micro_usdc",
                broker.claimableReserve(payer, who(str(s, ".node")))
            );
        } else {
            revert(string.concat("unknown action ", action));
        }
    }

    /// The listing as the on-chain directory reads it (R-01): from the first
    /// node through each next until address(0), each node's service URI,
    /// and the size; then isActiveTranscoder of each node the step names.
    /// It is held to the case's figures here, and the step joins the
    /// observed steps whose order checkExpected checks, with no numbers.
    function observeListing(string memory s) internal {
        string memory where = string.concat("step ", str(s, ".step"), " listing");
        string memory o = expectedObservation(str(s, ".step"));
        uint256 size = registry.getTranscoderPoolSize();
        expectEq(size, num(o, ".size"), string.concat(where, " size"));
        uint256 n = 0;
        for (address at = registry.getFirstTranscoderInPool(); at != address(0); n++) {
            string memory e = string.concat(o, ".listing[", vm.toString(n), "]");
            require(vm.keyExistsJson(vectors, e), string.concat(where, ": the walk is longer than the case's"));
            require(at == who(str(e, ".node")), string.concat(where, " ", vm.toString(n), ": not ", str(e, ".node")));
            require(
                eq(registry.getServiceURI(at), str(e, ".uri")),
                string.concat(where, " ", vm.toString(n), ": ", registry.getServiceURI(at))
            );
            at = registry.getNextTranscoderInPool(at);
        }
        require(
            !vm.keyExistsJson(vectors, string.concat(o, ".listing[", vm.toString(n), "]")),
            string.concat(where, ": the walk is shorter than the case's")
        );
        expectEq(n, size, string.concat(where, ": nodes walked, against the size"));

        string memory asked = string.concat(s, ".active_of");
        string[] memory names =
            vm.keyExistsJson(vectors, asked) ? abi.decode(vm.parseJson(vectors, asked), (string[])) : new string[](0);
        string memory shown = string.concat(o, ".active");
        uint256 want = vm.keyExistsJson(vectors, shown) ? vm.parseJsonKeys(vectors, shown).length : 0;
        expectEq(names.length, want, string.concat(where, ": active nodes stated"));
        for (uint256 i = 0; i < names.length; i++) {
            require(
                registry.isActiveTranscoder(who(names[i]))
                    == vm.parseJsonBool(vectors, string.concat(shown, ".", names[i])),
                string.concat(where, ": active ", names[i])
            );
        }
        observed(s, "", 0, "", 0);
    }

    /// The case's expected observation for `step`.
    function expectedObservation(string memory step) internal view returns (string memory o) {
        for (uint256 i = 0;; i++) {
            o = string.concat(path, ".expected.observed[", vm.toString(i), "]");
            require(vm.keyExistsJson(vectors, o), string.concat("no observation for step ", step));
            if (eq(str(o, ".step"), step)) return o;
        }
    }

    function observed(string memory s, string memory fieldA, uint256 a, string memory fieldB, uint256 b) internal {
        observedSteps.push(str(s, ".step"));
        observedFieldA.push(fieldA);
        observedA.push(a);
        observedFieldB.push(fieldB);
        observedB.push(b);
    }

    /// After every step, the Broker's USDC equals every deposit and
    /// earmark the case funded, plus the network share, plus what the
    /// holders' pots still hold (R-21).
    function holdsEverything(string memory where) internal view virtual {
        uint256 sum = broker.networkHeld() + potsHeld();
        for (uint256 i = 0; i < payers.length; i++) {
            (uint256 d,,) = broker.earmarkOf(who(payers[i]), address(0));
            sum += d;
            for (uint256 j = 0; j < nodes.length; j++) {
                (uint256 e,,) = broker.earmarkOf(who(payers[i]), who(nodes[j]));
                sum += e;
            }
        }
        expectEq(usdc.balanceOf(address(broker)), sum, string.concat(where, ": Broker USDC"));
        listingHolds(where);
    }

    /// The listing holds each registered node whose service URI is not
    /// empty once, and no other, and its size is their number (R-01): the
    /// walk, bounded by the size, visits registered nodes with a service
    /// URI, none twice, and each node a step published for is in it
    /// exactly when its service URI is not empty.
    function listingHolds(string memory where) internal view {
        uint256 size = registry.getTranscoderPoolSize();
        address[] memory walked = new address[](size);
        uint256 n = 0;
        for (
            address at = registry.getFirstTranscoderInPool();
            at != address(0);
            at = registry.getNextTranscoderInPool(at)
        ) {
            require(n < size, string.concat(where, ": the listing walks past its size"));
            require(registry.isRegistered(at), string.concat(where, ": an unregistered node listed"));
            require(bytes(registry.getServiceURI(at)).length > 0, string.concat(where, ": a node with no URI listed"));
            for (uint256 j = 0; j < n; j++) {
                require(walked[j] != at, string.concat(where, ": a node listed twice"));
            }
            walked[n++] = at;
        }
        expectEq(n, size, string.concat(where, ": the listing's size"));
        for (uint256 i = 0; i < publishers.length; i++) {
            address node = who(publishers[i]);
            bool found = false;
            for (uint256 j = 0; j < n; j++) {
                found = found || walked[j] == node;
            }
            require(
                found == (bytes(registry.getServiceURI(node)).length > 0),
                string.concat(where, ": ", publishers[i], " listed against its service URI")
            );
        }
    }

    /// The pots less the parts withdrawn and the pots released: 0 where no
    /// step forms a pot.
    function potsHeld() internal view virtual returns (uint256) {
        return 0;
    }

    /// What fee withdrawals and releases paid `a`: 0 where no step does.
    function feesPaidTo(address a) internal view virtual returns (uint256) {
        a;
        return 0;
    }

    function checkExpected() internal view virtual {
        string memory x = string.concat(path, ".expected");

        string[] memory names = vm.parseJsonKeys(vectors, string.concat(x, ".deposits_micro_usdc"));
        for (uint256 i = 0; i < names.length; i++) {
            (uint256 d,,) = broker.earmarkOf(who(names[i]), address(0));
            expectEq(d, num(x, string.concat(".deposits_micro_usdc.", names[i])), string.concat("deposit ", names[i]));
        }

        names = vm.parseJsonKeys(vectors, string.concat(x, ".earmarks_micro_usdc"));
        for (uint256 i = 0; i < names.length; i++) {
            string memory p = string.concat(".earmarks_micro_usdc.", names[i]);
            string[] memory ns = vm.parseJsonKeys(vectors, string.concat(x, p));
            for (uint256 j = 0; j < ns.length; j++) {
                (uint256 e,,) = broker.earmarkOf(who(names[i]), who(ns[j]));
                expectEq(e, num(x, string.concat(p, ".", ns[j])), string.concat("earmark ", names[i], " ", ns[j]));
            }
        }

        // What redemptions paid: what fee withdrawals and releases paid is
        // checked on its own.
        names = vm.parseJsonKeys(vectors, string.concat(x, ".paid_micro_usdc"));
        for (uint256 i = 0; i < names.length; i++) {
            expectEq(
                usdc.balanceOf(who(names[i])) - feesPaidTo(who(names[i])),
                num(x, string.concat(".paid_micro_usdc.", names[i])),
                string.concat("paid ", names[i])
            );
        }

        // A payer is minted exactly what it funds, so what it holds is
        // what release paid it, and, when it is also a node, what its
        // tickets paid it, checked above.
        names = vm.parseJsonKeys(vectors, string.concat(x, ".released_micro_usdc"));
        for (uint256 i = 0; i < names.length; i++) {
            string memory asNode = string.concat(".paid_micro_usdc.", names[i]);
            uint256 paid =
                vm.keyExistsJson(vectors, string.concat(x, asNode)) ? num(x, asNode) + feesPaidTo(who(names[i])) : 0;
            expectEq(
                usdc.balanceOf(who(names[i])) - paid,
                num(x, string.concat(".released_micro_usdc.", names[i])),
                string.concat("released ", names[i])
            );
        }

        expectEq(broker.networkHeld(), num(x, ".network_micro_usdc"), "network");

        string[] memory rounds = vm.parseJsonKeys(vectors, string.concat(x, ".fees_micro_usdc"));
        for (uint256 i = 0; i < rounds.length; i++) {
            uint256 r = vm.parseUint(rounds[i]);
            string memory p = string.concat(".fees_micro_usdc.", rounds[i]);
            string[] memory ns = vm.parseJsonKeys(vectors, string.concat(x, p));
            for (uint256 j = 0; j < ns.length; j++) {
                expectEq(
                    broker.feesOf(r, who(ns[j])),
                    num(x, string.concat(p, ".", ns[j])),
                    string.concat("fees round ", rounds[i], " ", ns[j])
                );
            }
        }
        rounds = vm.parseJsonKeys(vectors, string.concat(x, ".total_fees_micro_usdc"));
        for (uint256 i = 0; i < rounds.length; i++) {
            expectEq(
                broker.totalFees(vm.parseUint(rounds[i])),
                num(x, string.concat(".total_fees_micro_usdc.", rounds[i])),
                string.concat("total fees round ", rounds[i])
            );
        }

        string[] memory nums = listField(x, ".refused", "step");
        string[] memory codes = listField(x, ".refused", "code");
        expectEq(refusedSteps.length, nums.length, "refused steps");
        for (uint256 i = 0; i < nums.length; i++) {
            require(
                eq(refusedSteps[i], nums[i]) && eq(refusedCodes[i], codes[i]),
                string.concat(
                    "refusal ",
                    vm.toString(i),
                    ": got step ",
                    refusedSteps[i],
                    " ",
                    refusedCodes[i],
                    ", want step ",
                    nums[i],
                    " ",
                    codes[i]
                )
            );
        }

        nums = listField(x, ".observed", "step");
        expectEq(observedSteps.length, nums.length, "observed steps");
        for (uint256 i = 0; i < nums.length; i++) {
            require(eq(observedSteps[i], nums[i]), string.concat("observed ", vm.toString(i), ": step ", nums[i]));
            // A listing was held to its figures when it was read.
            if (bytes(observedFieldA[i]).length == 0) continue;
            string memory o = string.concat(x, ".observed[", vm.toString(i), "]");
            expectEq(observedA[i], num(o, observedFieldA[i]), string.concat("step ", nums[i], " ", observedFieldA[i]));
            expectEq(observedB[i], num(o, observedFieldB[i]), string.concat("step ", nums[i], " ", observedFieldB[i]));
        }
    }

    /// One field of each entry of a list. Read one by one: forge returns a
    /// lone match of `[*]` as a value, not a list.
    function listField(string memory x, string memory list, string memory field)
        internal
        view
        returns (string[] memory out)
    {
        string memory at = string.concat(x, list);
        uint256 n = 0;
        while (vm.keyExistsJson(vectors, string.concat(at, "[", vm.toString(n), "]"))) n++;
        out = new string[](n);
        for (uint256 i = 0; i < n; i++) {
            out[i] = str(at, string.concat("[", vm.toString(i), "].", field));
        }
    }

    // --- reading the examples --------------------------------------------

    /// A step names its round only when it is not round 2; a fund step
    /// with no earmark names no node, so absent numbers read as 0.
    function num(string memory at, string memory field) internal view returns (uint256) {
        string memory k = string.concat(at, field);
        if (!vm.keyExistsJson(vectors, k)) return eq(field, ".round") ? 2 : 0;
        return vm.parseUint(vm.parseJsonString(vectors, k));
    }

    /// A release step names no node when it is about the deposit.
    function optionalNode(string memory s) internal view returns (address) {
        return vm.keyExistsJson(vectors, string.concat(s, ".node")) ? who(str(s, ".node")) : address(0);
    }

    /// The step's `caller`; a step that names none is made by its `node`
    /// itself (R-26).
    function callerOr(string memory s) internal view returns (address) {
        return vm.keyExistsJson(vectors, string.concat(s, ".caller")) ? who(str(s, ".caller")) : who(str(s, ".node"));
    }

    function str(string memory at, string memory field) internal view returns (string memory) {
        return vm.parseJsonString(vectors, string.concat(at, field));
    }

    function remember(string[] storage list, string memory name) internal {
        for (uint256 i = 0; i < list.length; i++) {
            if (eq(list[i], name)) return;
        }
        list.push(name);
    }

    /// The ledger cases of the loaded examples not in `ran`.
    function ledgerCasesNotIn(string[] memory ran) internal view returns (string memory missing) {
        string[] memory ids = abi.decode(vm.parseJson(vectors, ".cases[*].id"), (string[]));
        string[] memory kinds = abi.decode(vm.parseJson(vectors, ".cases[*].kind"), (string[]));
        for (uint256 i = 0; i < ids.length; i++) {
            if (!eq(kinds[i], "ledger")) continue;
            bool found = false;
            for (uint256 j = 0; j < ran.length; j++) {
                found = found || eq(ids[i], ran[j]);
            }
            if (!found) missing = string.concat(missing, " ", ids[i]);
        }
    }
}
