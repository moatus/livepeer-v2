// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {vm} from "./Vm.sol";
import {Controller} from "../src/authority/Controller.sol";
import {Registry} from "../src/authority/Registry.sol";
import {RoundClock} from "../src/clock/RoundClock.sol";
import {Broker} from "../src/money/Broker.sol";
import {MockUSDC} from "../src/money/MockUSDC.sol";
import {Parameters} from "../src/authority/Parameters.sol";
import {Proxy} from "../src/authority/Proxy.sol";
import {Upgrades} from "../src/authority/Upgrades.sol";
import {ITicketBroker} from "../interfaces/ITicketBroker.sol";
import {IUpgrades} from "../interfaces/IUpgrades.sol";

/// A fresh payments deployment, the shared examples, and the steps a test
/// takes as a participant: register, fund, sign and redeem a ticket.
///
/// As every deployment does, it puts each upgradeable contract behind a
/// Proxy whose admin is Upgrades (rulebook R-27): the contract's code, then
/// its proxy, and the wiring names proxies. Upgrades is created last, by
/// an address of its own, so its address is known before the first proxy.
abstract contract PaymentsFixture {
    RoundClock internal clock;
    Registry internal registry;
    MockUSDC internal usdc;
    Broker internal broker;
    Controller internal controller;
    Parameters internal params;
    Upgrades internal upgrades;
    /// Where Upgrades will be: every proxy's admin, and what the stopped
    /// contracts ask.
    IUpgrades internal upgradesAt;
    /// The proxies made so far, and each one's side, for Upgrades.
    address[] internal proxies;
    IUpgrades.Side[] internal sides;

    string internal vectors;

    /// Deploys the five contracts at block 100 (round 1 starts there), then
    /// Parameters with the authority G and no token, pool or score source,
    /// then Upgrades. The Registry is given the address the Broker will be
    /// created at. No executor: nobody may draw the network share.
    function deploy() internal {
        deployBase(ahead(9));
        newParameters(address(0), address(0), address(0));
        newUpgrades();
    }

    function deployBase(address parameters) internal {
        deployBase(parameters, address(0));
    }

    /// The five contracts, the Broker given `parameters`, the address the
    /// caller then creates Parameters at with newParameters, and, unless it
    /// is address(0), `stakeLedger`, the address the caller then creates
    /// StakeLedger's proxy at, by its initialisation at the proxy's
    /// creation. Eight creations: the clock's code and proxy, MockUSDC, the
    /// Registry's and the Broker's code and proxy, and the Controller.
    function deployBase(address parameters, address stakeLedger) internal {
        vm.roll(100);
        delete proxies;
        delete sides;
        upgradesAt = IUpgrades(vm.computeCreateAddress(upgradesDeployer(), vm.getNonce(upgradesDeployer())));
        clock = RoundClock(
            behind(address(new RoundClock()), abi.encodeCall(RoundClock.initialize, ()), IUpgrades.Side.BOTH)
        );
        usdc = new MockUSDC();
        // The Registry's code and proxy, the Broker's code, then its proxy.
        address next = ahead(3);
        registry = Registry(behind(address(new Registry(clock, next)), "", IUpgrades.Side.BOTH));
        bytes memory init =
            stakeLedger == address(0) ? bytes("") : abi.encodeCall(Broker.initializeFeeShares, (stakeLedger));
        broker = Broker(
            behind(
                address(new Broker(usdc, registry, clock, Parameters(parameters), upgradesAt)),
                init,
                IUpgrades.Side.USDC
            )
        );
        require(address(broker) == next, "Broker at the address the Registry was given");
        controller = new Controller(address(registry), address(clock), address(broker));
        params = Parameters(parameters);
    }

    /// Parameters with the authority G (the shared examples' governance
    /// address) and the deployment's score source, pool and executor, at the
    /// address deployBase was given: two creations, its code and its proxy.
    function newParameters(address scoreSource, address pool, address executor) internal {
        address at = address(params);
        params = Parameters(
            behind(address(new Parameters(who("G"), clock, scoreSource, pool, executor)), "", IUpgrades.Side.BOTH)
        );
        require(address(params) == at, "Parameters at the address the Broker was given");
    }

    /// A proxy running `implementation`, `init` run in it at creation, its
    /// admin the address Upgrades will have, listed for Upgrades on `side`.
    function behind(address implementation, bytes memory init, IUpgrades.Side side)
        internal
        returns (address payable proxy)
    {
        proxy = payable(address(new Proxy(implementation, address(upgradesAt), init)));
        proxies.push(proxy);
        sides.push(side);
    }

    /// Upgrades, admin of every proxy made, reading the round through the
    /// clock's proxy, with U and S the shared examples' keys.
    function newUpgrades() internal {
        vm.prank(upgradesDeployer());
        upgrades = new Upgrades(address(clock), who("U"), who("S"), proxies, sides);
        require(address(upgrades) == address(upgradesAt), "Upgrades at the address its proxies name");
    }

    function upgradesDeployer() internal pure returns (address) {
        return who("Upgrades deployer");
    }

    /// The address of this contract's creation after `k` more.
    function ahead(uint256 k) internal view returns (address) {
        return vm.computeCreateAddress(address(this), vm.getNonce(address(this)) + k);
    }

    function loadVectors() internal {
        loadVectors("october-main-text-v9");
    }

    function loadVectors(string memory profile) internal {
        vectors = vm.readFile(string.concat(vm.projectRoot(), "/../vectors/", profile, ".json"));
    }

    function param(string memory name) internal view returns (uint256) {
        return vm.parseUint(vm.parseJsonString(vectors, string.concat(".parameters.", name)));
    }

    /// The id and kind of each case of the loaded examples that the examples
    /// of `newer` hold and those of `older` do not, in order: the cases
    /// `newer` added, read from the loaded profile.
    function casesAdded(string memory older, string memory newer)
        internal
        view
        returns (string[] memory ids, string[] memory kinds)
    {
        (string[] memory all, string[] memory allKinds) = casesNotIn(older);
        (string[] memory later,) = casesNotIn(newer);
        bool[] memory keep = new bool[](all.length);
        uint256 n = 0;
        for (uint256 i = 0; i < all.length; i++) {
            keep[i] = true;
            for (uint256 j = 0; j < later.length && keep[i]; j++) {
                keep[i] = !eq(later[j], all[i]);
            }
            if (keep[i]) n++;
        }
        (ids, kinds) = (new string[](n), new string[](n));
        n = 0;
        for (uint256 i = 0; i < all.length; i++) {
            if (keep[i]) (ids[n], kinds[n++]) = (all[i], allKinds[i]);
        }
    }

    /// The id and kind of each case of the loaded examples that the
    /// examples of `older` do not hold, in order.
    function casesNotIn(string memory older) internal view returns (string[] memory ids, string[] memory kinds) {
        string memory o = vm.readFile(string.concat(vm.projectRoot(), "/../vectors/", older, ".json"));
        string[] memory old = abi.decode(vm.parseJson(o, ".cases[*].id"), (string[]));
        string[] memory all = abi.decode(vm.parseJson(vectors, ".cases[*].id"), (string[]));
        string[] memory allKinds = abi.decode(vm.parseJson(vectors, ".cases[*].kind"), (string[]));
        bool[] memory added = new bool[](all.length);
        uint256 n = 0;
        for (uint256 i = 0; i < all.length; i++) {
            added[i] = true;
            for (uint256 j = 0; j < old.length && added[i]; j++) {
                added[i] = !eq(old[j], all[i]);
            }
            if (added[i]) n++;
        }
        (ids, kinds) = (new string[](n), new string[](n));
        n = 0;
        for (uint256 i = 0; i < all.length; i++) {
            if (added[i]) (ids[n], kinds[n++]) = (all[i], allKinds[i]);
        }
    }

    /// Index of a case in the examples file.
    function caseIndex(string memory id) internal view returns (uint256) {
        string[] memory ids = abi.decode(vm.parseJson(vectors, ".cases[*].id"), (string[]));
        for (uint256 i = 0; i < ids.length; i++) {
            if (eq(ids[i], id)) return i;
        }
        revert(string.concat("no case ", id));
    }

    // --- participants ---------------------------------------------------

    /// A throwaway key per name, made inside the test.
    function key(string memory name) internal pure returns (uint256) {
        return uint256(keccak256(abi.encodePacked("lp2 test key ", name)));
    }

    function who(string memory name) internal pure returns (address) {
        return vm.addr(key(name));
    }

    /// Starts rounds, 50 blocks apart, until `round` is current.
    function toRound(uint256 round) internal {
        while (clock.currentRound() < round) {
            vm.roll(block.number + clock.roundLength());
            clock.initializeRound();
        }
    }

    function register(string memory node) internal {
        vm.prank(who(node));
        registry.register();
    }

    /// Mints the payer exactly what it funds, then funds. Returns the
    /// revert data, empty when the step took effect. A refused step leaves
    /// the payer holding nothing it did not have.
    function fund(string memory payer, uint256 dep, address node, uint256 mark) internal returns (bytes memory) {
        address p = who(payer);
        usdc.mint(p, dep + mark);
        vm.prank(p);
        usdc.approve(address(broker), dep + mark);
        vm.prank(p);
        (bool ok, bytes memory ret) = address(broker).call(abi.encodeCall(Broker.fund, (dep, node, mark)));
        if (!ok) {
            vm.prank(p);
            usdc.transfer(address(0xdead), dep + mark);
            return ret;
        }
        return "";
    }

    /// `node` sets its own payout, as its operator key until it rotates.
    /// Returns the revert data, empty on success.
    function setPayout(string memory node, address payout) internal returns (bytes memory) {
        return setPayoutAs(who(node), who(node), payout);
    }

    /// `caller` sets `node`'s payout (R-01, R-26). Returns the revert data,
    /// empty on success.
    function setPayoutAs(address caller, address node, address payout) internal returns (bytes memory) {
        vm.prank(caller);
        (bool ok, bytes memory ret) = address(registry).call(abi.encodeCall(Registry.setPayout, (node, payout)));
        return ok ? bytes("") : ret;
    }

    /// `caller` proposes `next` as `node`'s operator key (R-26). Returns the
    /// revert data, empty on success.
    function setOperatorAs(address caller, address node, address next) internal returns (bytes memory) {
        vm.prank(caller);
        (bool ok, bytes memory ret) = address(registry).call(abi.encodeCall(Registry.setOperator, (node, next)));
        return ok ? bytes("") : ret;
    }

    /// `caller` accepts the proposal for `node` (R-26). Returns the revert
    /// data, empty on success.
    function acceptOperatorAs(address caller, address node) internal returns (bytes memory) {
        vm.prank(caller);
        (bool ok, bytes memory ret) = address(registry).call(abi.encodeCall(Registry.acceptOperator, (node)));
        return ok ? bytes("") : ret;
    }

    /// A name in the examples; `zero` is the address zero.
    function named(string memory name) internal pure returns (address) {
        return keccak256(bytes(name)) == keccak256("zero") ? address(0) : who(name);
    }

    /// `payer` asks to release `amount` from its deposit (node address(0))
    /// or its earmark for `node`. Returns the revert data, empty on success.
    function requestRelease(string memory payer, address node, uint256 amount) internal returns (bytes memory) {
        vm.prank(who(payer));
        (bool ok, bytes memory ret) = address(broker).call(abi.encodeCall(Broker.requestRelease, (node, amount)));
        return ok ? bytes("") : ret;
    }

    /// `payer` releases what is pending on its deposit (node address(0)) or
    /// its earmark for `node`. Returns the revert data, empty on success.
    function release(string memory payer, address node) internal returns (bytes memory) {
        vm.prank(who(payer));
        (bool ok, bytes memory ret) = address(broker).call(abi.encodeCall(Broker.release, (node)));
        return ok ? bytes("") : ret;
    }

    /// The ticket, signature and random value a payer gives a node, as the
    /// node's signer builds them. Every ticket wins.
    function ticket(string memory id, string memory payer, address node, uint256 created, uint256 face)
        internal
        view
        returns (ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand)
    {
        rand = uint256(keccak256(abi.encodePacked("rand ", id)));
        t = ITicketBroker.Ticket({
            recipient: node,
            sender: who(payer),
            faceValue: face,
            winProb: type(uint256).max,
            senderNonce: uint256(keccak256(abi.encodePacked("nonce ", id))) % 2 ** 32,
            recipientRandHash: keccak256(abi.encodePacked(rand)),
            auxData: abi.encodePacked(created, clock.blockHashForRound(created))
        });
        sig = signTicket(key(payer), t);
    }

    function ticketHash(ITicketBroker.Ticket memory t) internal pure returns (bytes32) {
        return keccak256(
            abi.encodePacked(
                t.recipient, t.sender, t.faceValue, t.winProb, t.senderNonce, t.recipientRandHash, t.auxData
            )
        );
    }

    function signTicket(uint256 pk, ITicketBroker.Ticket memory t) internal pure returns (bytes memory) {
        bytes32 digest = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", ticketHash(t)));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, digest);
        return abi.encodePacked(r, s, v);
    }

    /// Submits as the node does. Returns the revert data, empty on success.
    function redeem(ITicketBroker.Ticket memory t, bytes memory sig, uint256 rand) internal returns (bytes memory) {
        vm.prank(t.recipient);
        (bool ok, bytes memory ret) = address(broker).call(abi.encodeCall(Broker.redeemWinningTicket, (t, sig, rand)));
        return ok ? bytes("") : ret;
    }

    // --- refusals -------------------------------------------------------

    /// `caller` calls `target` with `data`. Returns the revert data, empty
    /// when the call took effect. A revert with no data is a failure of the
    /// test, never read as success.
    function as_(address caller, address target, bytes memory data) internal returns (bytes memory) {
        vm.prank(caller);
        (bool ok, bytes memory ret) = target.call(data);
        if (ok) return "";
        require(ret.length > 0, "reverted with no data");
        return ret;
    }

    /// The stable code a call was refused with: a custom error's name, or
    /// the kept revert text.
    function code(bytes memory ret) internal pure returns (string memory) {
        string[33] memory codes = [
            "NOT_REGISTERED",
            "TICKET_EXPIRED",
            "TICKET_USED",
            "TICKET_INVALID",
            "NOTHING_TO_PAY",
            "AMOUNT_TOO_LARGE",
            "RELEASE_NOT_READY",
            "PAYOUT_INVALID",
            "ROUND_NOT_OVER",
            "NOT_AUTHORIZED",
            "UNBOND_NOT_READY",
            "CUT_OUT_OF_RANGE",
            "CLAIM_TOO_EARLY",
            "CLAIM_EXPIRED",
            "ALREADY_CLAIMED",
            "SCORE_OUT_OF_RANGE",
            "NOT_CLAIMED",
            "NO_SUCH_ROUND",
            "SAME_NODE",
            "NOT_OPTED_IN",
            "STAKE_TOO_LOW",
            "NOT_VALIDATOR",
            "NOT_ADJUSTABLE",
            "SCHEDULE_RAISED",
            "VALUE_OUT_OF_RANGE",
            "IDENTITY_NOT_WHOLE",
            "NOTHING_PENDING",
            "OPERATOR_INVALID",
            "STOPPED",
            "ALREADY_STARTED",
            "NOT_STOPPED",
            "KEY_INVALID",
            "ALREADY_INITIALIZED"
        ];
        if (ret.length == 4) {
            for (uint256 i = 0; i < codes.length; i++) {
                if (bytes4(ret) == bytes4(keccak256(bytes(string.concat(codes[i], "()"))))) return codes[i];
            }
        }
        // R-16's POOL_INVALID names the pool; its code is the name alone.
        if (ret.length == 36 && bytes4(ret) == bytes4(keccak256("POOL_INVALID(address)"))) return "POOL_INVALID";
        if (ret.length > 4 && bytes4(ret) == bytes4(keccak256("Error(string)"))) {
            bytes memory body = new bytes(ret.length - 4);
            for (uint256 i = 0; i < body.length; i++) {
                body[i] = ret[i + 4];
            }
            return abi.decode(body, (string));
        }
        return "unknown revert";
    }

    function eq(string memory a, string memory b) internal pure returns (bool) {
        return keccak256(bytes(a)) == keccak256(bytes(b));
    }

    function expectEq(uint256 got, uint256 want, string memory what) internal pure {
        if (got != want) {
            revert(string.concat(what, ": got ", vm.toString(got), ", want ", vm.toString(want)));
        }
    }
}
