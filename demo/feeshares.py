"""./dev demo fee-shares: a holder's share of its node's USDC fees (rulebook
R-24), arriving as an upgrade of a system deployed from the code before it;
on a fresh local chain, with no node and no services.

Deploys the full system from the contracts of the last commit before the
fee share, BASE_COMMIT, built from that commit as git holds it: the
chain runs that commit's code, never code built from this tree. The demo
signs each ticket as the payer P and redeems it as its node, and starts
each round itself.

  1. Round 1: N and Z registered; O and D bond 13 and 80 LPT to N (the
     holders of the fee-split-half example); F is granted LPT; P funds.
  2. Round 2: N is paid by the old code. lp2-stake's three fee actions,
     run against it, send nothing and say why; its state says the Broker
     does not share fees.
  3. U announces the Broker's code -> this tree's Broker with
     initializeFeeShares(StakeLedger), by demo/public-run upgrade itself,
     run as a program. N is paid by the old code in every round of the
     notice. In A + 7 the command applies, alone in its block, not the
     first of its round; every view of the old code, over every account,
     round and ticket of the run, both slots of each proxy and the code at
     every address read the same at the block before the apply and at
     its block. Upgrades has nothing pending for the Broker, its proxy
     runs the new code, and stakeLedger() is StakeLedger.
  4. Round B, the apply's: N sets a share of 500,000 and Z, with no stake,
     sets 0, by lp2-stake. N's ticket in B still pays its whole half to
     the payout. In B + 1, N's ticket of the example's gross is split as
     the example says, Z's whole half goes to its pot, F bonds, O's
     withdrawal and Z's release are refused CLAIM_TOO_EARLY. In B + 2, O
     and D withdraw the example's parts, O again is refused
     ALREADY_CLAIMED; F, bonded in B + 1, withdraws B + 1's part, 0, and
     again is refused ALREADY_CLAIMED; Z's pot is released to its payout
     and a second release refused ALREADY_CLAIMED. lp2-stake's state
     shows N's share, its last pot and O's part.
  5. Every figure read from the chain beside the calculator's; the run is
     written as a ledger case ./calculator/check reproduces. lp2-explorer,
     this tree's, reads the deployment, and its fee share, pots, holders'
     withdrawals and releases equal the calculator's.

Exit 0 every check passed; 1 one failed; 2 the demo could not run.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import common as c
import rewards
import upgrade
import public_upgrade
from common import ADDR, C, KEY, CASES

# The full system's manifest, and the shared examples of the rulebook whose
# R-24 shares fees: the walk's case is checked against them. (The imports
# above read other manifests first.)
c.use("full-local.json", vectors="vectors/october-main-text-v7.json")

# The last commit before the fee share: the code the system is deployed
# from, and upgraded from.
BASE_COMMIT = "3012edea6db081a8cc4bdc48ca011923d045f891"
NEW = "contracts/src/money/Broker.sol:Broker"
WIN_ALWAYS = 2**256 - 1
REDEEM = upgrade.REDEEM
LPT = 10**18
HALF = CASES["fee-split-half"]   # N's split ticket: its gross, share, bonds, parts
STAKELESS = CASES["fee-split-no-stake"]   # Z's ticket: its gross
F_BOND = 7 * LPT


def stake_run(who: str, *argv: str) -> tuple[int, str]:
    """lp2-stake as `who`, as an operator runs it; its exit code and output."""
    done = subprocess.run([str(c.RUN / "bin" / "lp2-stake"), "--rpc-url", c.RPC, "--keystore-file", str(rewards.KEYS[who]),
                           "--keystore-password-file", str(c.RUN / "pw"), "--controller-address", C["Controller"],
                           "--stake-ledger-address", C["StakeLedger"], "--claims-address", C["Claims"],
                           "--registry-address", C["Registry"], "--lpt-address", C["TestLPT"],
                           "--usdc-address", C["MockUSDC"], *argv], capture_output=True, text=True)
    with open(c.RUN / "logs" / "lp2-stake.log", "a") as log:
        log.write(f"$ {who}: lp2-stake {' '.join(argv)}\n{done.stdout}{done.stderr}")
    return done.returncode, (done.stdout + done.stderr).strip()


def state(node: str, holder: str) -> dict[str, str]:
    code, out = stake_run(node, "state", ADDR[node], ADDR[holder])
    if code != 0:
        raise c.Failed(f"lp2-stake state: exit {code}: {out[-300:]}")
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def nonce(who: str) -> int:
    return int(c.rpc("eth_getTransactionCount", [ADDR[who], "latest"]), 16)


def next_round() -> int:
    """Mine to the end of the current round and start the next, as the
    keeper would."""
    left = c.round_started_at() + int(c.PARAMS["round_length_blocks"]) - c.block_number()
    if left > 0:
        c.mine(left)
    c.send(KEY["Keeper"], C["RoundClock"], "initializeRound()")
    return c.current_round()


def to_round(r: int) -> None:
    while c.current_round() < r:
        next_round()
    c.say(f"  round {c.current_round()}")


def ticket(node: str, face: int) -> dict:
    """A winning ticket from P to `node`, created this round and signed with
    P's key as the node's signer signs one, redeemed by the node: its
    receipt."""
    created = c.current_round()
    rand = int.from_bytes(os.urandom(32), "big")
    rand_hash = c.sh(["cast", "keccak", f"0x{rand:064x}"])
    nonce_ = int.from_bytes(os.urandom(4), "big")
    aux = f"{created:064x}{c.call(C['RoundClock'], 'blockHashForRound(uint256)', created):064x}"
    packed = (ADDR[node][2:] + ADDR["P"][2:]).lower() + f"{face:064x}{WIN_ALWAYS:064x}{nonce_:064x}" + rand_hash[2:] + aux
    sig = c.sh(["cast", "wallet", "sign", "--private-key", KEY["P"], c.sh(["cast", "keccak", "0x" + packed])])
    return c.send(KEY[node], C["Broker"], REDEEM, f"({ADDR[node]},{ADDR['P']},{face},{WIN_ALWAYS},{nonce_},{rand_hash},0x{aux})",
                  sig, rand)


def logged(r: dict, signature: str) -> list[tuple[list[int], list[int]]]:
    """Each event of `signature` the Broker logged in the receipt: its
    indexed fields and the words of its data."""
    return [([int(t, 16) for t in lg["topics"][1:]], public_upgrade.words_of(lg["data"])) for lg in r["logs"]
            if lg["address"].lower() == C["Broker"].lower() and lg["topics"][0] == c.topic(signature)]


# The Broker's events, and the data word of each figure read from them.
SETTLED = "FeeSettled(uint256,address,address,bytes32,uint256,uint256,uint256,address)"   # nodeAmount: word 2
SHARED = "FeeShared(uint256,address,bytes32,uint256,uint256)"   # toPot: word 2
WITHDRAWN = "FeesWithdrawn(address,address,uint256[],uint256)"   # amount: word 1
RELEASED = "FeePotsReleased(address,uint256[],uint256,address)"   # amount: word 1, payout: word 2


def to_pot(r: dict) -> int | None:
    """What the ticket redeemed in the receipt added to its pot, or None
    when it logged no FeeShared."""
    shared = logged(r, SHARED)
    return shared[0][1][2] if shared else None


def paid(node: str, face: int, note: str = "") -> dict:
    r = ticket(node, face)
    s = logged(r, SETTLED)
    c.check(f"round {c.current_round()}: {node} paid{note}, one ticket settled", (len(s), s[0][0][1] == int(ADDR[node], 16)),
            (1, True))
    return r


def not_sent(who: str, *argv: str) -> None:
    before = nonce(who)
    code, out = stake_run(who, *argv)
    c.check(f"{who}: lp2-stake {argv[0]} against the old Broker sends nothing and says why (exit 4, nonce unchanged)",
            (code, nonce(who) - before, out.startswith("not shared: ")), (4, 0, True))


def setup() -> None:
    upgrade.OUTSIDE = Path(tempfile.mkdtemp(prefix="lp2-fee-shares-demo-")).resolve()
    if upgrade.OUTSIDE.is_relative_to(c.ROOT):
        raise c.NotRun("the temporary directory is inside the repository")
    pw = c.RUN / "pw"
    pw.write_text(os.urandom(24).hex())
    pw.chmod(0o600)
    (upgrade.OUTSIDE / "pw").write_text(os.urandom(24).hex())
    (upgrade.OUTSIDE / "keys").mkdir(mode=0o700)
    for who in ("deployer", "N", "Z", "P", "O", "D", "F", "Keeper", "Upgrader", "Pauser", "Treasury"):
        c.new_key(who)
    for who in ("N", "Z", "P", "O", "D", "F"):
        rewards.KEYS[who] = c.keystore(who, pw)
    for role, who in (("upgrader", "Upgrader"), ("pauser", "Pauser")):
        c.sh(["cast", "wallet", "import", "-k", str(upgrade.OUTSIDE / "keys"), "--private-key", KEY[who],
              "--unsafe-password", (upgrade.OUTSIDE / "pw").read_text(), role])


def main():
    started = time.time()
    c.open_log()
    c.say("Fee shares: a holder's share of its node's USDC fees, arriving as an upgrade of a system deployed "
          f"from commit {BASE_COMMIT[:12]}")
    c.preflight(["chain", "explorer"], docker=False)
    c.build_ours()
    c.start_chain()
    c.rpc("evm_setIntervalMining", [0])
    c.rpc("evm_setAutomine", [True])   # each transaction alone in its block; the demo mines the rest
    try:
        return run(started)
    finally:
        shutil.rmtree(upgrade.OUTSIDE, ignore_errors=True) if upgrade.OUTSIDE != Path() else None


def run(started: float) -> int:
    setup()
    first_block = c.block_number()
    c.say(f"\n1. The full system deployed behind its proxies from commit {BASE_COMMIT}, built from that commit")
    base = c.deploy_at(BASE_COMMIT, c.FULL)
    for n in ("Broker", "TestLPT", "MockUSDC"):
        c.NAMES[C[n].lower()] = n
    upgrade.hand_to_command(first_block)
    old_code = upgrade.code_in_force("Broker")
    c.check("the Broker's code in force is the base commit's, which has no stakeLedger()",
            public_upgrade.simulate(C["Broker"], c.calldata("stakeLedger()"), ADDR["N"]) is not None, True)
    bonds = {h: int(v) for h, v in HALF["inputs"]["bonds_wei"].items()}
    for who, wei in (("O", bonds["O"]), ("D", bonds["D"]), ("F", F_BOND)):
        rewards.tx_step({"action": "grant_lpt", "to": who, "amount_wei": wei}, "deployer", C["TestLPT"],
                        "transfer(address,uint256)", ADDR[who], wei)
    for who in ("N", "Z"):
        rewards.tx_step({"action": "register", "node": who}, who, C["Registry"], "register()")
    rewards.bond("O", "N", bonds["O"])
    rewards.bond("D", "N", bonds["D"])
    face, gross, z_gross = c.ticket_face(), int(HALF["inputs"]["gross_micro_usdc"]), int(STAKELESS["inputs"]["gross_micro_usdc"])
    c.fund("P", 10 * face + gross + z_gross, 0, None)

    c.say("\n2. Round 2: N paid by the old code; lp2-stake's fee actions against it")
    to_round(2)
    paid("N", face, " by the old code")
    not_sent("N", "set-fee-share", ADDR["N"], HALF["inputs"]["kept_millionths"])
    not_sent("O", "withdraw-fees", ADDR["N"], "1")
    not_sent("O", "release-fee-pots", ADDR["Z"], "1")
    c.check("lp2-stake state: the Broker does not share fees", state("N", "O").get("shares_fees"), "false")

    a = c.current_round()
    c.say(f"\n3. Round {a} = A: U announces the Broker's code -> this tree's Broker with initializeFeeShares(StakeLedger)")
    p, log = upgrade.command("upgrade", "Broker", NEW, "--call", "initializeFeeShares(address)", C["StakeLedger"])
    rewards.wait("the announcement", lambda: bool(c.logs(C["Upgrades"],
                 "UpgradeAnnounced(address,address,bytes,uint256,uint256)")) or p.poll() is not None, 300)
    announced = c.logs(C["Upgrades"], "UpgradeAnnounced(address,address,bytes,uint256,uint256)")
    if not announced:
        raise c.Failed(f"the command exited {p.returncode} without announcing; see {c.where(log)}")
    w = public_upgrade.words_of(announced[-1]["data"])
    new_code = public_upgrade.address_of(w[0])
    c.check("announced in round A: applies from A + 7", w[2], a + 7)
    for r in range(a, a + 7):
        if r > a:
            to_round(r)
            paid("N", face, " by the old code, during the notice")
        c.check(f"round {r}: the Broker's code in force is the old code", upgrade.code_in_force("Broker"), old_code.lower())
        if p.poll() is not None:
            raise c.Failed(f"the command exited {p.returncode} during the notice; see {c.where(log)}")
    to_round(a + 7)
    try:
        code = p.wait(120)
    except subprocess.TimeoutExpired:
        raise c.Failed(f"the command did not finish within 120 s of round A + 7; see {c.where(log)}")
    for line in log.read_text().strip().splitlines()[-2:]:
        c.say(f"    {line[:200]}")
    c.check("demo/public-run upgrade applied and exited 0", code, 0)
    applied = [lg for lg in c.logs(C["Upgrades"], "UpgradeApplied(address,address,uint256,bool)")
               if int(lg["topics"][1], 16) == int(C["Broker"], 16)]
    block = int(applied[-1]["blockNumber"], 16)
    txs = c.rpc("eth_getBlockByNumber", [hex(block), False])["transactions"]
    starts = {int(lg["blockNumber"], 16) for lg in c.logs(C["RoundClock"], "RoundStarted(uint256,uint256,bytes32)")}
    c.check("applied in round A + 7, alone in its block, not the first block of its round, the block before it in "
            "the same round", (public_upgrade.words_of(applied[-1]["data"])[1], len(txs), block in starts,
                               c.current_round(block - 1) == c.current_round(block)), (a + 7, 1, False, True))
    upgrade.compare_at_apply(block, base / "out")
    c.check("after the apply: Upgrades has nothing pending for the Broker",
            public_upgrade.pending(C["Broker"])[0], "")
    c.check("the Broker's proxy runs the new code", upgrade.code_in_force("Broker"), new_code.lower())
    c.check("stakeLedger() is StakeLedger", public_upgrade.address_of(c.call(C["Broker"], "stakeLedger()")).lower(),
            C["StakeLedger"].lower())

    b = c.current_round()
    c.say(f"\n4. Round {b} = B: N sets its fee share, Z (no stake) sets 0")
    kept = HALF["inputs"]["kept_millionths"]
    rewards.stake("N", {"action": "set_fee_share", "node": "N", "kept_millionths": kept}, "set-fee-share", ADDR["N"], kept)
    rewards.stake("Z", {"action": "set_fee_share", "node": "Z", "kept_millionths": "0"}, "set-fee-share", ADDR["Z"], "0")
    code_, out = stake_run("N", "set-fee-share", ADDR["N"], kept)
    c.check("N's share again: lp2-stake sends nothing, done already", (code_, out.startswith("done already")), (0, True))
    before = c.call(C["MockUSDC"], "balanceOf(address)", ADDR["N"])
    r = paid("N", face, " in B, its share counting from B + 1")
    c.check("N's ticket in B: the whole node amount to its payout, nothing to a pot",
            (c.call(C["MockUSDC"], "balanceOf(address)", ADDR["N"]) - before, to_pot(r)), (logged(r, SETTLED)[0][1][2], None))

    to_round(b + 1)
    before = c.call(C["MockUSDC"], "balanceOf(address)", ADDR["N"])
    r = paid("N", gross, f" a ticket of {c.money(gross)} micro-USDC")
    want = HALF["expected"]
    c.check("N's ticket in B + 1 split as fee-split-half: the node amount, the payout's, the pot",
            (logged(r, SETTLED)[0][1][2], c.call(C["MockUSDC"], "balanceOf(address)", ADDR["N"]) - before, to_pot(r)),
            (int(want["node_micro_usdc"]), int(want["payout_micro_usdc"]), int(want["pot_micro_usdc"])))
    r = paid("Z", z_gross, f" a ticket of {c.money(z_gross)} micro-USDC")
    z_pot = to_pot(r)
    c.check("Z's ticket: its whole node amount into the pot", z_pot, logged(r, SETTLED)[0][1][2])
    rewards.bond("F", "N", F_BOND)
    rewards.stake("O", {"action": "withdraw_fees", "holder": "O", "node": "N", "rounds": [b + 1]},
                  "withdraw-fees", ADDR["N"], str(b + 1), want="CLAIM_TOO_EARLY")
    rewards.stake("O", {"action": "release_fee_pots", "caller": "O", "node": "Z", "rounds": [b + 1]},
                  "release-fee-pots", ADDR["Z"], str(b + 1), want="CLAIM_TOO_EARLY")

    to_round(b + 2)
    got = {}
    for h in ("O", "D"):
        rec = rewards.stake(h, {"action": "withdraw_fees", "holder": h, "node": "N", "rounds": [b + 1]},
                            "withdraw-fees", ADDR["N"], str(b + 1))
        got[h] = str(logged(c.receipt(rec["tx"]), WITHDRAWN)[0][1][1])
    c.check("O and D withdraw their parts of B + 1 as fee-split-half gives them", got, want["parts_micro_usdc"])
    rewards.stake("O", {"action": "withdraw_fees", "holder": "O", "node": "N", "rounds": [b + 1]},
                  "withdraw-fees", ADDR["N"], str(b + 1), want="ALREADY_CLAIMED")
    rec = rewards.stake("F", {"action": "withdraw_fees", "holder": "F", "node": "N", "rounds": [b + 1]},
                        "withdraw-fees", ADDR["N"], str(b + 1))
    c.check("F, bonded in B + 1, withdraws B + 1's part: 0", logged(c.receipt(rec["tx"]), WITHDRAWN)[0][1][1], 0)
    rewards.stake("F", {"action": "withdraw_fees", "holder": "F", "node": "N", "rounds": [b + 1]},
                  "withdraw-fees", ADDR["N"], str(b + 1), want="ALREADY_CLAIMED")
    rec = rewards.stake("O", {"action": "release_fee_pots", "caller": "O", "node": "Z", "rounds": [b + 1]},
                        "release-fee-pots", ADDR["Z"], str(b + 1))
    rel = logged(c.receipt(rec["tx"]), RELEASED)[0][1]
    c.check("Z's pot of B + 1 released whole to its payout, Z", (rel[1], c.name(public_upgrade.address_of(rel[2]))),
            (z_pot, "Z"))
    rewards.stake("O", {"action": "release_fee_pots", "caller": "O", "node": "Z", "rounds": [b + 1]},
                  "release-fee-pots", ADDR["Z"], str(b + 1), want="ALREADY_CLAIMED")
    st = state("N", "O")
    c.check("lp2-stake state: N's share, its pot of B + 1 and O's part, withdrawn",
            (st.get("shares_fees"), st.get("fee_share"), st.get("fee_pot_last"), st.get("holder_fee_part_last"),
             st.get("holder_fee_part_last_withdrawn")),
            ("true", kept, want["pot_micro_usdc"], want["parts_micro_usdc"]["O"], "true"))

    c.say("\n5. Every figure, read from the chain, beside the calculator's")
    ordered, views, calc = c.reconcile("At the end of the run")
    c.scan(ordered, ["Broker"])
    c.write_case("fee-shares-run", ordered, views)
    explorer_figures(first_block, calc)
    return c.finish(started, f"a system deployed from {BASE_COMMIT[:12]} took the fee share by an upgrade with every "
                             "view the same across the apply; the split, the withdrawals, the release and every "
                             "refusal are the shared examples'; every figure equals the calculator's.")


def explorer_figures(first_block: int, calc: dict) -> None:
    """lp2-explorer's fee-share figures for N and Z, read at the chain's
    newest block, beside the calculator's."""
    port = c.PORT["explorer"]
    rewards.start_explorer("explorer", port, c.RUN / "explorer-index", c.RPC, first_block=first_block)
    block = c.block_number()
    by_address = {a.lower(): n for n, a in ADDR.items()}
    for node in ("N", "Z"):
        path = f"/orchestrators/{ADDR[node]}.json"
        now = rewards.explorer_at(path, block)["testnet"]["round"]
        got: list = []
        rewards.wait(f"lp2-explorer's {path}, its fee pots of every round, at one block",
                     lambda: bool(got.append(rewards.explorer_span(path, ("fee_share.pots",), now)) or got[-1]), 90)
        doc = got[-1]["fee_share"]
        pots = {str(p["round"]): str(p["pot_usdc_micro"]) for p in doc["pots"]}
        want_pots = {r: v[node] for r, v in calc["fee_pots_micro_usdc"].items() if v.get(node, "0") != "0"}
        held = {by_address[h["address"].lower()]: str(h["usdc_micro"]) for h in doc["withdrawn_by_holder"]}
        released = {by_address[h["address"].lower()]: str(h["usdc_micro"]) for h in doc["released_to_payout"]}
        want_held = calc["fees_withdrawn_micro_usdc"] if node == "N" else {}
        want_released = {p: v for p, v in calc["pots_released_micro_usdc"].items() if node == "Z"}
        c.check(f"lp2-explorer, {node}: its fee pots, holders' withdrawals and releases, as the calculator's",
                (pots, held, released), (want_pots, want_held, want_released))
    c.stop("explorer")
