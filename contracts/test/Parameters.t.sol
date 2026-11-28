// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm} from "./Vm.sol";
import {FullFixture, LyingPool, OtherExecutor} from "./FullFixture.sol";
import {ScoreStub} from "./RewardsFixture.sol";
import {Parameters} from "../src/authority/Parameters.sol";
import {Scores} from "../src/scores/Scores.sol";
import {IStakeLedger} from "../interfaces/IStakeLedger.sol";
import {IUpgrades} from "../interfaces/IUpgrades.sol";
import {Buyback} from "../src/money/Buyback.sol";
import {TestPool} from "../src/money/TestPool.sol";
import {MockUSDC} from "../src/money/MockUSDC.sol";
import {RewardMath} from "../src/math/RewardMath.sol";
import {IParameters} from "../interfaces/IParameters.sol";

/// Parameters (rulebook v5, R-25): every `parameters` case of the shared
/// examples, step by step, on a Parameters built for the case beside the
/// deployment the demo makes, with its pool and tokens. Every input and
/// expected number is read from vectors/october-main-text-v9.json.
///
/// After every step, the values of every round that has started are the
/// values that round started with, for every group: the values of a round,
/// never the values now. An observed schedule is held to the case's
/// ceiling at that round's position, exactly.
///
/// test_half_life_420_residues prints the ceiling of every round from 100
/// to 519 under the half-life of 420 the case parameters-half-life
/// announces; contracts/check holds each to R-05's exact inequality and to
/// the calculator.
/// Answers any call with one word, or reverts when the word is 2^256 - 1:
/// an executor that says no, or something that is not a yes.
contract Answers {
    uint256 private immutable word;

    constructor(uint256 word_) {
        word = word_;
    }

    fallback(bytes calldata) external returns (bytes memory) {
        require(word != type(uint256).max, "no answer");
        return abi.encode(word);
    }
}

/// An executor that answers yes and then `size` bytes more, or, with size
/// 0, spends all the gas it is given and never answers.
contract LongAnswer {
    uint256 private immutable size;

    constructor(uint256 size_) {
        size = size_;
    }

    fallback() external {
        uint256 n = size;
        assembly {
            if iszero(n) { for {} 1 {} {} }
            mstore(0, 1)
            return(0, add(32, n))
        }
    }
}

contract ParametersTest is FullFixture {
    event log_named_uint(string key, uint256 val);
    event log_string(string val);

    uint256 private constant GROUPS = 10;

    Parameters internal p;
    /// The case's names for addresses: the deployment's score source and
    /// pool, and every address its `addresses` gives.
    string[] internal names;
    address[] internal addrs;

    string internal at;
    string[] internal announcedSteps;
    uint256[] internal announcedFrom;
    string[] internal refusedSteps;
    string[] internal refusedCodes;
    string[] internal observedSteps;
    bytes[] internal observedValues;
    /// The observation's ceiling, or 2^256 - 1 when it has none.
    uint256[] internal observedCeiling;
    uint256[] internal observedFrom;
    /// keccak of valuesAt(group, round) when round had started, by group
    /// and round: 0 until then.
    mapping(uint256 => mapping(uint256 => bytes32)) internal started;

    function setUp() external {
        loadVectors("october-main-text-v9");
    }

    // --- the shared examples ----------------------------------------------

    function test_parameters_emission() external {
        parametersCase("parameters-emission");
    }

    function test_parameters_half_life() external {
        parametersCase("parameters-half-life");
    }

    function test_parameters_drop() external {
        parametersCase("parameters-drop");
    }

    function test_parameters_drop_840() external {
        parametersCase("parameters-drop-840");
    }

    function test_parameters_schedule_replaced() external {
        parametersCase("parameters-schedule-replaced");
    }

    function test_parameters_buyback() external {
        parametersCase("parameters-buyback");
    }

    function test_parameters_delays() external {
        parametersCase("parameters-delays");
    }

    function test_parameters_score_source() external {
        parametersCase("parameters-score-source");
    }

    function test_parameters_set_size() external {
        parametersCase("parameters-set-size");
    }

    function test_parameters_refusal_order() external {
        parametersCase("parameters-refusal-order");
    }

    function test_parameters_executor() external {
        parametersCase("parameters-executor");
    }

    /// Every `parameters` case rulebook v8 adds to v7's, found by comparing
    /// the two examples files, each on a fresh deployment: the state is put
    /// back after each, and a case counts once its replay has checked its
    /// last figure.
    function test_parameters_cases_v8_adds() external {
        (string[] memory ids, string[] memory kinds) = casesAdded("october-main-text-v7", "october-main-text-v8");
        uint256 n = 0;
        uint256 here = 0;
        for (uint256 i = 0; i < ids.length; i++) {
            if (!eq(kinds[i], "parameters")) continue;
            here++;
            uint256 fresh = vm.snapshotState();
            if (parametersCase(ids[i])) n++;
            require(vm.revertToState(fresh), "the state put back");
        }
        require(here > 0, "v8 adds no parameters case");
        expectEq(n, here, "parameters cases v8 adds, replayed");
    }

    /// Each case of kind `parameters` in the examples has a test above, or
    /// is one v8 adds, which test_parameters_cases_v8_adds replays.
    function test_every_parameters_case_is_run() external view {
        string[11] memory run = [
            "parameters-emission",
            "parameters-half-life",
            "parameters-drop",
            "parameters-drop-840",
            "parameters-schedule-replaced",
            "parameters-buyback",
            "parameters-delays",
            "parameters-score-source",
            "parameters-set-size",
            "parameters-refusal-order",
            "parameters-executor"
        ];
        string[] memory ids = abi.decode(vm.parseJson(vectors, ".cases[*].id"), (string[]));
        string[] memory kinds = abi.decode(vm.parseJson(vectors, ".cases[*].kind"), (string[]));
        (string[] memory added,) = casesAdded("october-main-text-v7", "october-main-text-v8");
        uint256 seen;
        for (uint256 i = 0; i < ids.length; i++) {
            if (!eq(kinds[i], "parameters")) continue;
            bool found;
            for (uint256 j = 0; j < added.length; j++) {
                found = found || eq(added[j], ids[i]);
            }
            if (found) continue;
            for (uint256 j = 0; j < run.length; j++) {
                found = found || eq(run[j], ids[i]);
            }
            require(found, string.concat("parameters case not run: ", ids[i]));
            seen++;
        }
        require(seen == run.length, "a case run here is not in the examples");
    }

    /// A case's world: the deployment the demo makes, then a Parameters
    /// with the authority the case names, the deployment's Scores as its
    /// score source, the deployment's pool "Pool" and its Buyback "Buyback" as
    /// the executor, which accepts a pool with Pool's code and the two
    /// tokens. Each name under `addresses` is made as the case describes
    /// it; one that gives `accepts` is an executor of another design that
    /// accepts those pools, made once every pool is.
    function world() internal {
        deployFull(1_000_000_000e18, 0);
        // The deployment's real Scores: an address with code and no
        // acceptsPool, which parameters-executor names for group 10. A
        // Parameters case reads no score from it.
        Scores s = new Scores(registry, clock, IStakeLedger(address(params)), params);
        name("Scores", address(s));
        name("Pool", address(pool));
        name("Buyback", address(buyback));
        name("MockUSDC", address(usdc));
        name("TestLPT", address(lpt));
        name("OtherToken", address(new MockUSDC()));
        // The case's Parameters, behind a proxy as the deployment's is.
        p = Parameters(
            behind(
                address(
                    new Parameters(
                        who(str(at, ".inputs.authority")), clock, address(s), address(pool), address(buyback)
                    )
                ),
                "",
                IUpgrades.Side.BOTH
            )
        );
        string memory a = string.concat(at, ".inputs.addresses");
        if (!vm.keyExistsJson(vectors, a)) return;
        string[] memory ns = vm.parseJsonKeys(vectors, a);
        for (uint256 i = 0; i < ns.length; i++) {
            string memory e = string.concat(a, ".", ns[i]);
            if (vm.keyExistsJson(vectors, string.concat(e, ".accepts"))) {
                continue;
            } else if (!vm.parseJsonBool(vectors, string.concat(e, ".code"))) {
                name(ns[i], who(ns[i]));
            } else if (!vm.keyExistsJson(vectors, string.concat(e, ".pinned_pool_code"))) {
                name(ns[i], address(new ScoreStub()));
            } else {
                address t0 = addressOf(str(e, ".token0"));
                address t1 = addressOf(str(e, ".token1"));
                // A pool with the pinned code is a TestPool; one without is
                // a pool of other code that reports the tokens it is given.
                address made = vm.parseJsonBool(vectors, string.concat(e, ".pinned_pool_code"))
                    ? address(new TestPool(t0, t1))
                    : address(new LyingPool(t0, t1));
                name(ns[i], made);
            }
        }
        for (uint256 i = 0; i < ns.length; i++) {
            string memory e = string.concat(a, ".", ns[i], ".accepts");
            if (!vm.keyExistsJson(vectors, e)) continue;
            OtherExecutor x = new OtherExecutor(broker, p, clock);
            string[] memory pools = strings(e);
            for (uint256 j = 0; j < pools.length; j++) {
                x.accept(addressOf(pools[j]));
            }
            name(ns[i], address(x));
        }
    }

    /// True once the case's last figure is checked.
    function parametersCase(string memory id) internal returns (bool checked) {
        at = string.concat(".cases[", vm.toString(caseIndex(id)), "]");
        world();
        for (uint256 i = 0;; i++) {
            string memory s = string.concat(at, ".inputs.steps[", vm.toString(i), "]");
            if (!vm.keyExistsJson(vectors, s)) break;
            this.runStep(s, string.concat(id, " step ", str(s, ".step")));
        }
        checkExpected(id);
        return true;
    }

    /// One step, then the holding check, in a call frame of its own.
    function runStep(string memory s, string memory where) external {
        require(msg.sender == address(this), "the runner only");
        toRound(vm.parseUint(str(s, ".round")));
        holdsStarted(where);
        step(s);
        holdsStarted(where);
    }

    function step(string memory s) internal {
        string memory action = str(s, ".action");
        address caller = vm.keyExistsJson(vectors, string.concat(s, ".caller")) ? who(str(s, ".caller")) : address(0);
        uint256 group = vm.parseUint(str(s, ".group"));
        if (eq(action, "announce")) {
            string[] memory raw = strings(string.concat(s, ".values"));
            uint256[] memory values = new uint256[](raw.length);
            for (uint256 i = 0; i < raw.length; i++) {
                values[i] = valueOf(raw[i]);
            }
            vm.prank(caller);
            (bool ok, bytes memory ret) = address(p).call(abi.encodeCall(IParameters.announce, (group, values)));
            if (ok) {
                announcedSteps.push(str(s, ".step"));
                announcedFrom.push(abi.decode(ret, (uint256)));
            } else {
                refused(s, ret);
            }
        } else if (eq(action, "withdraw")) {
            vm.prank(caller);
            (bool ok, bytes memory ret) = address(p).call(abi.encodeCall(IParameters.withdraw, (group)));
            if (!ok) refused(s, ret);
        } else if (eq(action, "observe")) {
            uint256 r = vm.parseUint(str(s, ".at_round"));
            uint256[] memory v = p.valuesAt(group, r);
            observedSteps.push(str(s, ".step"));
            observedValues.push(abi.encode(v));
            observedCeiling.push(
                group == 3 ? RewardMath.ceiling(RewardMath.position(v[0], v[1], v[2], r)) : type(uint256).max
            );
            observedFrom.push(0);
        } else if (eq(action, "observe_pending")) {
            (uint256[] memory v, uint256 from) = p.pending(group);
            observedSteps.push(str(s, ".step"));
            observedValues.push(abi.encode(v));
            observedCeiling.push(type(uint256).max);
            observedFrom.push(from);
        } else {
            revert(string.concat("unknown action ", action));
        }
    }

    function refused(string memory s, bytes memory ret) internal {
        require(ret.length > 0, "reverted with no data");
        refusedSteps.push(str(s, ".step"));
        refusedCodes.push(code(ret));
    }

    /// Every round that has started keeps the values it started with, in
    /// every group: a round is first recorded once it is current.
    function holdsStarted(string memory where) internal {
        uint256 now_ = clock.currentRound();
        for (uint256 g = 1; g <= GROUPS; g++) {
            for (uint256 r = 0; r <= now_; r++) {
                bytes32 h = keccak256(abi.encode(p.valuesAt(g, r)));
                if (started[g][r] == 0) started[g][r] = h;
                require(
                    started[g][r] == h,
                    string.concat(where, ": group ", vm.toString(g), " changed in started round ", vm.toString(r))
                );
            }
        }
    }

    function checkExpected(string memory id) internal view {
        string memory x = string.concat(at, ".expected");

        uint256 n = count(string.concat(x, ".announced"));
        expectEq(announcedSteps.length, n, string.concat(id, ": announcements"));
        for (uint256 i = 0; i < n; i++) {
            string memory e = string.concat(x, ".announced[", vm.toString(i), "]");
            require(eq(announcedSteps[i], str(e, ".step")), string.concat(id, ": announced step ", str(e, ".step")));
            expectEq(
                announcedFrom[i],
                vm.parseUint(str(e, ".counts_from")),
                string.concat(id, " step ", str(e, ".step"), ": counts from")
            );
        }

        n = count(string.concat(x, ".refused"));
        expectEq(refusedSteps.length, n, string.concat(id, ": refused steps"));
        for (uint256 i = 0; i < n; i++) {
            string memory e = string.concat(x, ".refused[", vm.toString(i), "]");
            require(
                eq(refusedSteps[i], str(e, ".step")) && eq(refusedCodes[i], str(e, ".code")),
                string.concat(
                    id,
                    ": refusal ",
                    vm.toString(i),
                    ": got step ",
                    refusedSteps[i],
                    " ",
                    refusedCodes[i],
                    ", want step ",
                    str(e, ".step"),
                    " ",
                    str(e, ".code")
                )
            );
        }

        n = count(string.concat(x, ".observed"));
        expectEq(observedSteps.length, n, string.concat(id, ": observed steps"));
        for (uint256 i = 0; i < n; i++) {
            string memory e = string.concat(x, ".observed[", vm.toString(i), "]");
            string memory where = string.concat(id, " step ", str(e, ".step"));
            require(eq(observedSteps[i], str(e, ".step")), string.concat(where, ": observed out of order"));
            uint256[] memory got = abi.decode(observedValues[i], (uint256[]));
            string[] memory want = strings(string.concat(e, ".values"));
            expectEq(got.length, want.length, string.concat(where, ": values"));
            for (uint256 j = 0; j < want.length; j++) {
                expectEq(got[j], valueOf(want[j]), string.concat(where, ": value ", vm.toString(j)));
            }
            if (vm.keyExistsJson(vectors, string.concat(e, ".ceiling_wei"))) {
                expectEq(observedCeiling[i], vm.parseUint(str(e, ".ceiling_wei")), string.concat(where, ": ceiling"));
            }
            if (vm.keyExistsJson(vectors, string.concat(e, ".counts_from"))) {
                expectEq(observedFrom[i], vm.parseUint(str(e, ".counts_from")), string.concat(where, ": counts from"));
            }
        }
    }

    // --- the pool check (R-25: the executor is asked) ----------------

    /// A pool with the pinned code that reports USDC as both of its tokens
    /// is refused POOL_INVALID at the announce: the Buyback asks for one of
    /// each of the deployment's two tokens, not two that each belong.
    function test_a_pool_of_one_token_twice_is_refused() external {
        deployFull(1_000_000_000e18, 0);
        LyingPool ours = new LyingPool(address(usdc), address(lpt));
        LyingPool same = new LyingPool(address(usdc), address(usdc));
        Buyback pinned = new Buyback(params, broker, clock, lpt, usdc, address(ours).codehash, upgradesAt);
        Parameters q = new Parameters(who("G"), clock, address(0), address(ours), address(pinned));
        require(address(same).codehash == address(ours).codehash, "one code");
        expectEq(announceOn(q, address(ours)).length, 0, "the deployment's two tokens");
        expectPoolInvalid(announceOn(q, address(same)), address(same), "USDC twice");
    }

    /// An executor that cannot say yes refuses every pool: one that reverts,
    /// one with code but no acceptsPool, one that answers no, one that
    /// answers a word that is not true, and address(0), the executor of a
    /// deployment with none. The Buyback, asked of the same pool, says yes.
    function test_an_executor_that_cannot_answer_refuses_the_pool() external {
        deployFull(1_000_000_000e18, 0);
        address[5] memory cannot = [
            address(new Answers(type(uint256).max)),
            address(new ScoreStub()),
            address(new Answers(0)),
            address(new Answers(2)),
            address(0)
        ];
        string[5] memory what = ["reverts", "no acceptsPool", "no", "not a bool", "address(0)"];
        for (uint256 i = 0; i < cannot.length; i++) {
            Parameters q = new Parameters(who("G"), clock, address(0), address(pool), cannot[i]);
            expectPoolInvalid(announceOn(q, address(pool)), address(pool), what[i]);
        }
        Parameters yes = new Parameters(who("G"), clock, address(0), address(pool), address(buyback));
        expectEq(announceOn(yes, address(pool)).length, 0, "the Buyback says yes");
    }

    /// An executor whose answer is a yes followed by a megabyte, or that
    /// never answers, still leaves the announcement gas to refuse with
    /// POOL_INVALID(pool) (R-25): the Parameters copy at most one word of
    /// the answer and keep gas back for the refusal. The change already
    /// pending is still pending, as it was. The announcement is given 4
    /// million gas: copying a megabyte answer would take more than the
    /// executor left.
    function test_an_executor_whose_answer_is_huge_or_endless_refuses_the_pool() external {
        deployFull(1_000_000_000e18, 0);
        address[2] memory odd = [address(new LongAnswer(1 << 20)), address(new LongAnswer(0))];
        string[2] memory what = ["a yes and a megabyte", "no answer, all gas spent"];
        for (uint256 i = 0; i < odd.length; i++) {
            Parameters q = new Parameters(who("G"), clock, address(0), address(pool), address(buyback));
            expectEq(announceOn(q, address(pool)).length, 0, "a change pending, put to the Buyback");
            uint256[] memory e = new uint256[](1);
            e[0] = uint256(uint160(odd[i]));
            vm.prank(who("G"));
            q.announce(10, e);
            uint256[] memory v = new uint256[](4);
            (v[0], v[1], v[2], v[3]) = (uint256(uint160(address(pool))), 7200, 10_000, 1);
            vm.prank(who("G"));
            (bool ok, bytes memory ret) = address(q).call{gas: 4_000_000}(abi.encodeCall(IParameters.announce, (9, v)));
            require(!ok, string.concat(what[i], ": accepted"));
            expectPoolInvalid(ret, address(pool), what[i]);
            (uint256[] memory still,) = q.pending(9);
            expectEq(still.length == 4 ? still[1] : 0, 3600, string.concat(what[i], ": the pending change"));
        }
    }

    function announceOn(Parameters q, address poolAddress) internal returns (bytes memory) {
        uint256[] memory v = new uint256[](4);
        (v[0], v[1], v[2], v[3]) = (uint256(uint160(poolAddress)), 3600, 10_000, 1);
        vm.prank(who("G"));
        (bool ok, bytes memory ret) = address(q).call(abi.encodeCall(IParameters.announce, (9, v)));
        return ok ? bytes("") : ret;
    }

    function expectPoolInvalid(bytes memory ret, address poolAddress, string memory what) internal pure {
        require(
            keccak256(ret) == keccak256(abi.encodeWithSelector(IParameters.POOL_INVALID.selector, poolAddress)),
            string.concat(what, ": not POOL_INVALID(pool)")
        );
    }

    // --- counts and words the shared examples do not reach ----------------

    /// A Parameters of this deployment, with a stub score source, the
    /// deployment's pool and its Buyback as the executor.
    function freshParameters() internal returns (Parameters q, address scores) {
        deployFull(1_000_000_000e18, 0);
        scores = address(new ScoreStub());
        q = new Parameters(who("G"), clock, scores, address(pool), address(buyback));
    }

    function announceAs(Parameters q, uint256 group, uint256[] memory v) internal returns (string memory) {
        vm.prank(who("G"));
        (bool ok, bytes memory ret) = address(q).call(abi.encodeCall(IParameters.announce, (group, v)));
        return ok ? "" : code(ret);
    }

    function list(uint256 a, uint256 b, uint256 c, uint256 d, uint256 n) internal pure returns (uint256[] memory v) {
        uint256[4] memory all = [a, b, c, d];
        v = new uint256[](n);
        for (uint256 i = 0; i < n; i++) {
            v[i] = all[i];
        }
    }

    function expectCode(string memory got, string memory want, string memory what) internal pure {
        require(
            eq(got, want), string.concat(what, ": got ", bytes(got).length == 0 ? "accepted" : got, ", want ", want)
        );
    }

    /// The emission takes three values and the schedule two: a list of
    /// another length is VALUE_OUT_OF_RANGE, even one whose shares sum to
    /// the whole, and the schedule's before any raise is weighed.
    function test_a_wrong_count_of_values_is_out_of_range() external {
        (Parameters q,) = freshParameters();
        expectCode(announceAs(q, 2, list(900_000, 10_000, 50_000, 40_000, 4)), "VALUE_OUT_OF_RANGE", "emission, 4");
        expectCode(announceAs(q, 2, list(990_000, 10_000, 0, 0, 2)), "VALUE_OUT_OF_RANGE", "emission, 2");
        expectCode(announceAs(q, 3, list(0, 0, 0, 0, 1)), "VALUE_OUT_OF_RANGE", "schedule, 1");
        expectCode(announceAs(q, 3, list(0, 420, 1, 0, 3)), "VALUE_OUT_OF_RANGE", "schedule, 3");
        expectCode(announceAs(q, 3, list(0, 420, 0, 0, 2)), "", "schedule, 2");
        expectCode(announceAs(q, 2, list(900_000, 50_000, 50_000, 0, 3)), "", "emission, 3");
    }

    /// An address is a word of 160 bits: one above, whose low 160 bits name
    /// a score source or the pinned pool, is VALUE_OUT_OF_RANGE, not that
    /// address.
    function test_an_address_word_above_160_bits_is_out_of_range() external {
        (Parameters q, address scores) = freshParameters();
        uint256 high = 1 << 160;
        expectCode(announceAs(q, 6, list(high | uint160(scores), 0, 0, 0, 1)), "VALUE_OUT_OF_RANGE", "source");
        expectCode(
            announceAs(q, 9, list(high | uint160(address(pool)), 3600, 10_000, 1, 4)), "VALUE_OUT_OF_RANGE", "pool"
        );
        expectCode(announceAs(q, 6, list(uint160(scores), 0, 0, 0, 1)), "", "the source's own word");
        expectCode(announceAs(q, 9, list(uint160(address(pool)), 3600, 10_000, 1, 4)), "", "the pool's own word");
    }

    /// A number with no group is NOT_ADJUSTABLE in each view too.
    function test_the_views_refuse_a_number_with_no_group() external {
        (Parameters q,) = freshParameters();
        uint256[2] memory none = [uint256(0), GROUPS + 1];
        for (uint256 i = 0; i < 2; i++) {
            (bool ok, bytes memory ret) = address(q).call(abi.encodeCall(IParameters.valuesAt, (none[i], 1)));
            expectCode(ok ? "" : code(ret), "NOT_ADJUSTABLE", string.concat("valuesAt ", vm.toString(none[i])));
            (ok, ret) = address(q).call(abi.encodeCall(IParameters.pending, (none[i])));
            expectCode(ok ? "" : code(ret), "NOT_ADJUSTABLE", string.concat("pending ", vm.toString(none[i])));
        }
    }

    /// A change is pending until the round it counts from starts; in that
    /// round pending shows none, and valuesAt the change.
    function test_pending_ends_in_the_round_the_change_counts_from() external {
        (Parameters q,) = freshParameters();
        uint256 r = clock.currentRound();
        expectCode(announceAs(q, 4, list(9, 0, 0, 0, 1)), "", "reward delay 9");
        toRound(r + 6);
        (uint256[] memory v, uint256 from) = q.pending(4);
        expectEq(from, r + 7, "pending the round before");
        expectEq(v.length == 1 ? v[0] : 0, 9, "the pending value");
        toRound(r + 7);
        (v, from) = q.pending(4);
        expectEq(from, 0, "pending in the round it counts from");
        expectEq(v.length, 0, "values pending in the round it counts from");
        expectEq(q.valuesAt(4, r + 7)[0], 9, "in force from that round");
    }

    // --- the pool's runtime -----------------------------------------

    /// A pool that passes the check at the announce still passes at use only
    /// if nothing can change or remove its code: TestPool is deployed
    /// directly, and its runtime has no SELFDESTRUCT and no DELEGATECALL.
    /// The walk reads the deployed pool's code instruction by instruction.
    /// It is not vacuous: the same code holds 0xff bytes, as push data or
    /// in the metadata, which a scan of every byte would take for
    /// SELFDESTRUCT.
    function test_the_pool_runtime_has_no_selfdestruct_or_delegatecall() external {
        deployFull(1_000_000_000e18, 0);
        bytes memory code = address(pool).code;
        require(code.length > 0, "no pool code");
        (bool found, uint256 at_) = forbiddenAt(code);
        require(
            !found,
            string.concat(
                "TestPool's runtime: opcode ", vm.toString(abi.encodePacked(code[at_])), " at byte ", vm.toString(at_)
            )
        );
        require(bytesOf(code, 0xff) > 0, "the runtime has no 0xff byte at all: the push-data skip is not shown");
    }

    /// The first SELFDESTRUCT (0xff) or DELEGATECALL (0xf4) among `code`'s
    /// instructions, and its offset. The walk steps over each PUSH1 to
    /// PUSH32's data and stops where Solidity's trailing metadata starts:
    /// the last two bytes give its length, and it starts with a CBOR map.
    function forbiddenAt(bytes memory code) internal pure returns (bool found, uint256 at_) {
        uint256 n = code.length;
        require(n >= 2, "no metadata length");
        uint256 meta = (uint256(uint8(code[n - 2])) << 8) | uint8(code[n - 1]);
        require(meta + 2 <= n, "the metadata is longer than the code");
        uint256 end = n - 2 - meta;
        require(uint8(code[end]) & 0xe0 == 0xa0, "no CBOR map where the metadata starts");
        for (uint256 i = 0; i < end; i++) {
            uint8 op = uint8(code[i]);
            if (op == 0xff || op == 0xf4) return (true, i);
            if (op >= 0x60 && op <= 0x7f) i += op - 0x5f;
        }
    }

    function bytesOf(bytes memory code, uint8 b) internal pure returns (uint256 n) {
        for (uint256 i = 0; i < code.length; i++) {
            if (uint8(code[i]) == b) n++;
        }
    }

    // --- the hard core: the ceiling after a change, exact --------------------

    /// parameters-half-life's change: (0, 420) announced in round 94 counts
    /// from round 101. Prints "H420(R): values V, position P, ceiling C"
    /// for every round R from 100 to 519: V is the schedule Parameters holds
    /// for R, P is R's position under it, in 840ths of a halving, and C its
    /// ceiling. The positions run 99 to 937 by 2, so every odd residue
    /// below 840 is printed once. contracts/check holds each C to
    /// R-05's exact inequality at P, and every round to the calculator.
    function test_half_life_420_residues() external {
        at = string.concat(".cases[", vm.toString(caseIndex("parameters-half-life")), "]");
        world();
        toRound(94);
        uint256[] memory v = new uint256[](2);
        v[1] = 420;
        vm.prank(who("G"));
        expectEq(p.announce(3, v), 101, "counts from");
        for (uint256 r = 100; r < 520; r++) {
            uint256[] memory s = p.valuesAt(3, r);
            uint256 pos = RewardMath.position(s[0], s[1], s[2], r);
            expectEq(pos, r == 100 ? 99 : 101 + 2 * (r - 101), "the position");
            emit log_string(string.concat(
                    "H420(",
                    vm.toString(r),
                    "): values ",
                    string.concat(vm.toString(s[0]), "/", vm.toString(s[1]), "/", vm.toString(s[2])),
                    ", position ",
                    vm.toString(pos),
                    ", ceiling ",
                    vm.toString(RewardMath.ceiling(pos))
                ));
        }
    }

    // --- reading the examples ------------------------------------------------

    function name(string memory n, address a) internal {
        names.push(n);
        addrs.push(a);
    }

    function addressOf(string memory n) internal view returns (address) {
        for (uint256 i = 0; i < names.length; i++) {
            if (eq(names[i], n)) return addrs[i];
        }
        revert(string.concat("no address named ", n));
    }

    /// A decimal value, or the address the case gave a name.
    function valueOf(string memory raw) internal view returns (uint256) {
        bytes1 c = bytes(raw)[0];
        return c >= "0" && c <= "9" ? vm.parseUint(raw) : uint256(uint160(addressOf(raw)));
    }

    function strings(string memory key) internal view returns (string[] memory out) {
        out = new string[](count(key));
        for (uint256 i = 0; i < out.length; i++) {
            out[i] = vm.parseJsonString(vectors, string.concat(key, "[", vm.toString(i), "]"));
        }
    }

    function count(string memory key) internal view returns (uint256 n) {
        while (vm.keyExistsJson(vectors, string.concat(key, "[", vm.toString(n), "]"))) n++;
    }

    function str(string memory s, string memory field) internal view returns (string memory) {
        return vm.parseJsonString(vectors, string.concat(s, field));
    }
}
