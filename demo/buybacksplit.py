"""./dev demo buyback-split: what a buy does not burn is paid out (rulebook
R-28), arriving as an upgrade of a system deployed from the code before it;
on a fresh local chain, with no node and no services.

Deploys the full system from the contracts of the last commit before the
split, BASE_COMMIT, built from that commit as git holds it, then replaces
Claims, the Buyback and Parameters with this tree's code by demo/public-run
upgrade, run as a program. The demo signs each ticket as the payer P and
redeems it as the node N, starts each round, mints each round's shares and
makes each buy itself, and moves the chain's time so the pool's average is
an interval old at each buy.

  1. Round 1: N and the validators V1 to V3 registered and bonded, holder
     O bonded to N; P funds; the pool seeded and poked.
  2. V1 to V3 opt in in round 2, with stake. N paid in every round from
     round 2; a buy, burning all it gets, every
     other round. In round A, U announces the three new codes: Claims, the
     Buyback with initializeClaims(Claims), and Parameters. In A + 7 the
     command applies each, in that order, each alone in its block and not
     the first of its round; at the block before each apply and at its
     block every view of the old code, over every account, round, group
     and ticket of the run, both slots of each proxy and the code at every
     address read the same. After the Buyback's apply, claims() is Claims.
  3. In that round, G announces a schedule drop of 840 steps, the split
     600,000 / 250,000 / 250,000 and a buy every 2 rounds, all counting
     seven rounds later, from S. Until S the buys still burn all they get,
     and nothing reaches Claims.
  4. From S: N paid and a buy in S; N paid and no buy in S + 1 (the buy
     refused ALREADY_BOUGHT); a buy and no fees in S + 2. Each buy burns
     its burn share, sends the treasury its cut and hands Claims the
     validators' and nodes' amounts. The share mints divide the validators'
     amount; N's claims pay the node slice into N's one pot; O withdraws
     its parts and two validators theirs. lp2-keeper makes each closing
     burn once its window has closed, and a burn too early and a second
     burn are refused. Supply falls by exactly what is burned.
  5. Every figure read from the chain beside the calculator's: the run as a
     ledger case, and its buys that burned all they got, with the pool's
     steps, as a buyback case, each reproduced by ./calculator/check. Then
     the per-round measurements: N's fees, its emission paid, N(R),
     paid(R) and what the closing burn burned, and what N earned for equal
     work in a round with a buy and one without.

Exit 0 every check passed; 1 one failed; 2 the demo could not run.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import common as c
import buyback as bb
import feeshares as fs
import ledgercase
import public_upgrade
import rewards
import upgrade
from common import ADDR, C, KEY, CASES, PARAMS

# The full system's manifest, and the shared examples of the rulebook whose
# R-28 pays out what a buy does not burn. (The imports above read other
# manifests first.)
c.use("full-local.json", vectors="vectors/october-main-text-v8.json")

# The last commit before the split: the code the system is deployed from,
# and upgraded from.
BASE_COMMIT = "65b0312c19d69a0262636385d641106647fa66dd"
# The three new codes, in the order they are applied, each with its
# initialisation call.
NEW = (("Claims", "contracts/src/money/Claims.sol:Claims", ()),
       ("Buyback", "contracts/src/money/Buyback.sol:Buyback", ("--call", "initializeClaims(address)")),
       ("Parameters", "contracts/src/authority/Parameters.sol:Parameters", ()))
VIEWED = (*upgrade.VIEWED, "Buyback", "TestPool")
LPT = 10**18
FACE = 100_000_000   # each of N's tickets: 100 USDC, half of it the network's
SEED = next(s for s in CASES["buyback-walk"]["inputs"]["steps"] if s["action"] == "seed")
BONDS = {("N", "N"): 500 * LPT, ("O", "N"): 1_500 * LPT, ("V1", "V1"): 3_000 * LPT, ("V2", "V2"): 2_000 * LPT,
         ("V3", "V3"): 1_000 * LPT}
CUTS = {"N": 100_000, "V1": 100_000}
# The split, its groups and values as G announces them (R-25): one halving
# of the schedule, the burn and the two cuts, and a buy every 2 rounds.
SPLIT = (("3", ["840", "840"]), ("8", ["600000", "250000", "250000"]),
         ("9", ["Pool", PARAMS["buyback_twap_seconds"], PARAMS["buyback_max_slippage_ppm"], "2"]))
INTERVAL = int(PARAMS["buyback_twap_seconds"])
CREDITED = "BoughtCredited(uint256,uint256,uint256,uint256,uint256)"   # amount, treasury, validators, nodes
BOUGHT_CLAIMED = "BoughtClaimed(address,uint256,uint256,uint256)"     # paid, cut
UNPAID_BURNED = c.UNPAID_BURNED
ANNOUNCED = "Announced(uint256,uint256[],uint256)"
POOL_STEPS: list[tuple[dict, str, dict]] = []   # the buyback case's steps: receipt, action, fields
LAST_FULL_BURN: list[dict] = []   # the receipt of the last buy that burned all it got


# --- rounds, tickets and buys -------------------------------------------------

def supply() -> int:
    return c.call(C["TestLPT"], "totalSupply()")


def lpt_of(who: str) -> int:
    return c.call(C["TestLPT"], "balanceOf(address)", C.get(who) or ADDR[who])


def mint_shares(r: int) -> None:
    rewards.tx_step({"action": "mint_shares", "caller": "Keeper", "earned_round": r}, "Keeper", C["Claims"],
                    "mintRoundShares(uint256)", r)


def to_round(r: int, minting_from: int | None = None) -> None:
    """Start rounds until `r` is current, as the keeper would; from round
    `minting_from` on, each ended round's shares are minted once the next
    has started."""
    while c.current_round() < r:
        ended = c.current_round()
        fs.next_round()
        if minting_from is not None and ended >= minting_from:
            mint_shares(ended)
    c.say(f"  round {c.current_round()}")


def pay(note: str = "") -> dict:
    """One of N's tickets, of FACE, redeemed: a step of both cases."""
    r = fs.paid("N", FACE, note)
    POOL_STEPS.append((r, "job", {"face_micro_usdc": str(FACE)}))
    return r


def poke() -> None:
    r = c.send(KEY["Keeper"], C["Buyback"], "poke()")
    POOL_STEPS.append((r, "poke", {}))


def buy() -> dict:
    """The buy, an interval after the pool's average was last recorded (by
    the first poke, then by each buy): its figures from the chain, with
    what it moved."""
    c.rpc("evm_increaseTime", [INTERVAL])
    before = {"supply": supply(), "Treasury": lpt_of("Treasury"), "Claims": lpt_of("Claims"),
              "held": c.call(C["Broker"], "networkHeld()")}
    r = c.send(KEY["Keeper"], C["Buyback"], "buy()", gas=bb.GAS)
    if r["status"] != "0x1":
        raise c.Failed(f"round {c.current_round()}: the buy was refused {bb.refusal_of(r)}")
    got = bb.bought_of(r)
    POOL_STEPS.append((r, "buy", {"bought": got}))
    c.record({"action": "buy", "usdc_micro_usdc": got["usdc_in_micro_usdc"], "lpt_wei": got["lpt_out_wei"]}, r)
    credited = [public_upgrade.words_of(lg["data"]) for lg in r["logs"]
                if lg["address"].lower() == C["Claims"].lower() and lg["topics"][0] == c.topic(CREDITED)]
    moved = {"burned": before["supply"] - supply(), "Treasury": lpt_of("Treasury") - before["Treasury"],
             "Claims": lpt_of("Claims") - before["Claims"], "spent": before["held"] - c.call(C["Broker"], "networkHeld()")}
    return {"round": c.current_round(), "receipt": r, "bought": got, "moved": moved,
            "credited": credited[0] if credited else None}


def show_buy(b: dict) -> None:
    got, m = b["bought"], b["moved"]
    c.say(f"  round {b['round']}'s buy: {bb.usdc(got['usdc_in_micro_usdc'])} USDC for {c.lpt(got['lpt_out_wei'])} LPT; "
          f"burned {c.lpt(got['burned_wei'])}" + (
              f", treasury {c.lpt(b['credited'][1])}, validators V(R) {c.lpt(b['credited'][2])}, nodes N(R) "
              f"{c.lpt(b['credited'][3])}" if b["credited"] else ", nothing handed to Claims"))
    c.check(f"round {b['round']}: the network share held fell by what the buy spent, supply by what it burned",
            (m["spent"], m["burned"]), (int(got["usdc_in_micro_usdc"]), int(got["burned_wei"])))


def full_burn(b: dict) -> None:
    show_buy(b)
    m = b["moved"]
    c.check(f"round {b['round']}: the buy burned all it got; nothing reached Claims or the treasury",
            (b["bought"]["burned_wei"], b["credited"], m["Claims"], m["Treasury"]), (b["bought"]["lpt_out_wei"], None, 0, 0))
    LAST_FULL_BURN[:] = [b["receipt"]]


def split(b: dict) -> None:
    show_buy(b)
    got, m, (amount, treasury, validators, nodes) = b["bought"], b["moved"], b["credited"]
    c.check(f"round {b['round']}: what was not burned went to Claims, which sent the treasury its cut and kept "
            "V(R) and N(R), as its BoughtCredited says",
            (int(got["lpt_out_wei"]) - int(got["burned_wei"]), m["Treasury"], m["Claims"]),
            (amount, treasury, validators + nodes))
    c.check(f"round {b['round']}: Claims' boughtOf gives what it credited",
            c.words(C["Claims"], "boughtOf(uint256)", b["round"]), [nodes, validators, 0, 0])


def refused(who: str, fields: dict, to: str, signature: str, *args, want: str) -> None:
    """A call `who` would make now, refused with `want`: a step of the
    case, placed at the block it was refused at, and nothing sent."""
    b = c.block_number()
    got = public_upgrade.simulate(to, c.calldata(signature, *args), ADDR[who])
    c.record(fields, block=b, code=got)
    c.check(f"{who}'s {fields['action']} {fields.get('earned_round', '')} is refused".replace("  ", " "), got, want)


def keeper_once() -> str:
    done = subprocess.run([str(c.RUN / "bin" / "lp2-keeper"), "--rpc-url", c.RPC, "--keystore-file",
                           str(rewards.KEYS["Keeper"]), "--keystore-password-file", str(c.RUN / "pw"),
                           "--controller-address", C["Controller"], "--claims-address", C["Claims"], "--once"],
                          capture_output=True, text=True, timeout=120)
    out = (done.stdout + done.stderr).strip()
    with open(c.RUN / "logs" / "keeper.log", "a") as log:
        log.write(out + "\n")
    for line in out.splitlines()[2:]:
        c.say(f"    lp2-keeper: {line}")
    if done.returncode not in (0, 3):
        raise c.Failed(f"lp2-keeper --once exited {done.returncode}: {out[-300:]}")
    return out


def burns() -> dict[int, tuple[int, dict]]:
    """Each closing burn on the chain: its round, what it burned and its log."""
    return {int(lg["topics"][1], 16): (public_upgrade.words_of(lg["data"])[0], lg)
            for lg in c.logs(C["Claims"], UNPAID_BURNED)}


def burn_steps() -> list[dict]:
    """The closing burns the keeper sent, as steps of the case."""
    out = []
    for r, (_, lg) in burns().items():
        tx = c.rpc("eth_getTransactionByHash", [lg["transactionHash"]])
        out.append({"fields": {"action": "burn_unpaid", "caller": c.name(tx["from"]), "earned_round": r},
                    "block": int(lg["blockNumber"], 16), "index": int(lg["transactionIndex"], 16),
                    "seq": 3 * 10**9 + int(lg["blockNumber"], 16), "tx": lg["transactionHash"]})
    return out


# --- the upgrade ----------------------------------------------------------------

def announce_all(a: int) -> dict[str, str]:
    """U announces each new code in round A by the command, which is
    killed once it has announced; each new code's address."""
    codes = {}
    for name, source, call in NEW:
        args = (*call, C["Claims"]) if call else ()
        p, log = upgrade.command("upgrade", name, source, *args, hold="announced")
        upgrade.killed_at(p, log, "announced")
        w = public_upgrade.words_of(next(lg for lg in reversed(c.logs(
            C["Upgrades"], "UpgradeAnnounced(address,address,bytes,uint256,uint256)"))
            if int(lg["topics"][1], 16) == int(C[name], 16))["data"])
        codes[name] = public_upgrade.address_of(w[0])
        c.check(f"{name}'s new code announced in round A: applies from A + 7", w[2], a + 7)
    return codes


def apply(name: str, source: str, call: tuple, code: str, base_out: Path) -> None:
    """The command run again for `name`: it applies the pending
    announcement; then every view compared across the apply."""
    args = (*call, C["Claims"]) if call else ()
    p, log = upgrade.command("upgrade", name, source, *args)
    try:
        exit_code = p.wait(120)
    except subprocess.TimeoutExpired:
        raise c.Failed(f"the command did not apply {name} within 120 s; see {c.where(log)}")
    for line in log.read_text().strip().splitlines()[-1:]:
        c.say(f"    {line[:200]}")
    c.check(f"demo/public-run upgrade applied {name} and exited 0", exit_code, 0)
    applied = [lg for lg in c.logs(C["Upgrades"], "UpgradeApplied(address,address,uint256,bool)")
               if int(lg["topics"][1], 16) == int(C[name], 16)]
    block = int(applied[-1]["blockNumber"], 16)
    txs = c.rpc("eth_getBlockByNumber", [hex(block), False])["transactions"]
    starts = {int(lg["blockNumber"], 16) for lg in c.logs(C["RoundClock"], "RoundStarted(uint256,uint256,bytes32)")}
    c.check(f"{name} applied alone in its block, not the first block of its round, the block before it in the same "
            "round", (len(txs), block in starts, c.current_round(block - 1) == c.current_round(block)), (1, False, True))
    upgrade.compare_at_apply(block, base_out, applied=name, viewed=VIEWED)
    c.check(f"{name}: nothing pending in Upgrades, and its proxy runs the new code",
            (public_upgrade.pending(C[name])[0], upgrade.code_in_force(name)), ("", code.lower()))


# --- the run --------------------------------------------------------------------

def setup() -> None:
    upgrade.OUTSIDE = Path(tempfile.mkdtemp(prefix="lp2-buyback-split-demo-")).resolve()
    if upgrade.OUTSIDE.is_relative_to(c.ROOT):
        raise c.NotRun("the temporary directory is inside the repository")
    pw = c.RUN / "pw"
    pw.write_text(os.urandom(24).hex())
    pw.chmod(0o600)
    (upgrade.OUTSIDE / "pw").write_text(os.urandom(24).hex())
    (upgrade.OUTSIDE / "keys").mkdir(mode=0o700)
    for who in ("deployer", "N", "P", "O", "V1", "V2", "V3", "G", "Keeper", "Upgrader", "Pauser", "Treasury"):
        c.new_key(who)
    for who in ("N", "P", "O", "V1", "V2", "V3", "Keeper"):
        rewards.KEYS[who] = c.keystore(who, pw)
    for role, who in (("upgrader", "Upgrader"), ("pauser", "Pauser")):
        c.sh(["cast", "wallet", "import", "-k", str(upgrade.OUTSIDE / "keys"), "--private-key", KEY[who],
              "--unsafe-password", (upgrade.OUTSIDE / "pw").read_text(), role])


def main():
    started = time.time()
    c.open_log()
    c.say("Buyback split: what a buy does not burn paid out, arriving as an upgrade of a system deployed from commit "
          f"{BASE_COMMIT[:12]}")
    c.preflight(["chain"], docker=False)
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
    base_out = c.deploy_at(BASE_COMMIT, c.FULL) / "out"
    for n in ("Broker", "TestLPT", "MockUSDC", "Buyback", "Parameters", "Claims"):
        c.NAMES[C[n].lower()] = n
    c.NAMES[C["TestPool"].lower()] = "Pool"   # as the shared examples name the deployment's pool
    upgrade.hand_to_command(first_block)
    c.check("the Buyback's code in force is the base commit's, which has no claims()",
            public_upgrade.simulate(C["Buyback"], c.calldata("claims()"), ADDR["N"]) is not None, True)
    genesis = int(c.MANIFEST["lpt"]["genesis_supply_wei"])
    c.CASE_INPUTS.update({"authority": "G", "lpt_supply_wei": str(genesis)})
    for (holder, node), wei in BONDS.items():
        rewards.tx_step({"action": "grant_lpt", "to": holder, "amount_wei": wei}, "deployer", C["TestLPT"],
                        "transfer(address,uint256)", ADDR[holder], wei)
    for who in ("N", "V1", "V2", "V3"):
        rewards.tx_step({"action": "register", "node": who}, who, C["Registry"], "register()")
    for who, cut in CUTS.items():
        rewards.stake(who, {"action": "set_cut", "node": who, "cut_millionths": cut}, "set-cut", ADDR[who], str(cut))
    for (holder, node), wei in BONDS.items():
        rewards.bond(holder, node, wei)
    c.fund("P", 40 * FACE, 0, None)
    seed_usdc, seed_lpt = int(SEED["usdc_micro_usdc"]), int(SEED["lpt_wei"])
    c.send(KEY["deployer"], C["MockUSDC"], "mint(address,uint256)", C["TestPool"], seed_usdc)
    c.send(KEY["deployer"], C["TestLPT"], "transfer(address,uint256)", C["TestPool"], seed_lpt)
    r = c.send(KEY["deployer"], C["TestPool"], "mint(address)", ADDR["deployer"])
    POOL_STEPS.append((r, "seed", {"usdc_micro_usdc": str(seed_usdc), "lpt_wei": str(seed_lpt)}))
    poke()
    c.say(f"  N, V1 to V3 registered and bonded, O bonded to N; P funded; the pool seeded with "
          f"{bb.usdc(seed_usdc)} USDC and {c.lpt(seed_lpt)} LPT, and poked")

    c.say("\n2. The old code: N paid each round, a buy burning all it gets every other round")
    to_round(2)
    for v in ("V1", "V2", "V3"):   # a validator is seated by its stake at the start of the round
        c.send(KEY[v], C["Scores"], "optIn(address)", ADDR[v])
    pay(" by the old code")
    to_round(3)
    pay(" by the old code")
    full_burn(buy())
    a = c.current_round()
    c.say(f"\n  Round {a} = A: U announces the three new codes, each by demo/public-run upgrade, killed once it has "
          "announced")
    codes = announce_all(a)
    for r in range(a + 1, a + 7):
        to_round(r)
        pay(" by the old code, during the notice")
        if r % 2 == 1:
            full_burn(buy())
    to_round(a + 7)
    u = c.current_round()
    c.say(f"\n  Round A + 7 = {u}: each code applied by the command, in the order Claims, the Buyback, Parameters")
    for name, source, call in NEW:
        apply(name, source, call, codes[name], base_out)
    c.check("after the Buyback's apply: claims() is Claims",
            public_upgrade.address_of(c.call(C["Buyback"], "claims()")).lower(), C["Claims"].lower())
    c.check("group 8 is still 10^6, 0, 0 in the apply's round",
            c.words(C["Parameters"], "valuesAt(uint256,uint256)", 8, u)[2:], [10**6, 0, 0])

    c.say(f"\n3. Round {u}: G announces the drop, the split and a buy every 2 rounds")
    pay(" by the new code")
    for group, values in SPLIT:
        chain_values = [C["TestPool"] if v == "Pool" else v for v in values]
        r = rewards.tx_step({"action": "announce", "caller": "G", "group": group, "values": values}, "G",
                            C["Parameters"], "announce(uint256,uint256[])", group, "[" + ",".join(chain_values) + "]")
        announced = [lg for lg in c.receipt(r["tx"])["logs"] if lg["topics"][0] == c.topic(ANNOUNCED)]
        counts = public_upgrade.words_of(announced[0]["data"])[1]   # (values, countsFrom): word 0 is the offset
        c.check(f"group {group} announced: counts from round {u + 7}", counts, u + 7)
    s = u + 7
    for r in range(u + 1, s):
        to_round(r)
        pay()
        if r % 2 == 1:
            b = buy()
            full_burn(b)
            c.check(f"round {r}: boughtOf is all 0", c.words(C["Claims"], "boughtOf(uint256)", r), [0, 0, 0, 0])
    last_full = LAST_FULL_BURN[0]

    c.say(f"\n4. From round S = {s}: the split")
    c.say(f"  round {s - 1}: the shares of rounds 1 to {s - 2} minted, late, as anyone may")
    for r in range(1, s - 1):
        mint_shares(r)
    to_round(s, minting_from=s - 2)
    c.check(f"round {s}: V1 to V3 are the validators", rewards.members_at(s), ["V1", "V2", "V3"])
    c.check(f"round {s}: group 8 is the split", c.words(C["Parameters"], "valuesAt(uint256,uint256)", 8, s)[2:],
            [600_000, 250_000, 250_000])
    pay(", equal work, in a round with a buy")
    bought_rounds = [s]
    split(buy())
    to_round(s + 1, minting_from=s - 2)
    pay(", equal work, in a round with no buy")
    c.check(f"round {s + 1}: a buy is refused until round {s + 2}, one every 2 rounds",
            public_upgrade.simulate(C["Buyback"], c.calldata("buy()"), ADDR["Keeper"]), f"ALREADY_BOUGHT({s + 2})")
    to_round(s + 2, minting_from=s - 2)
    bought_rounds.append(s + 2)
    split(buy())
    c.check(f"round {s + 2}: nobody was paid fees", c.call(C["Broker"], "totalFees(uint256)", s + 2), 0)
    to_round(s + 7, minting_from=s - 2)
    claimed = rewards.claim("N", "N", s)["tx"]
    paid_b = [public_upgrade.words_of(lg["data"]) for lg in c.receipt(claimed)["logs"]
              if lg["topics"][0] == c.topic(BOUGHT_CLAIMED)]
    c.check(f"N's claim of round {s} pays it a part of N(R), its cut to its payout and the rest to its one pot",
            (len(paid_b), paid_b[0][0] > 0 if paid_b else False), (1, True))
    for v in ("V1", "V2"):
        got = rewards.withdraw(v, v, [s], validator=True)["moved"]
        c.say(f"  {v} withdraws its part of its validator pot of round {s}: {c.lpt(got)} LPT")
    to_round(s + 8, minting_from=s - 2)
    rewards.claim("N", "N", s + 1)
    for h in ("O", "N"):
        got = rewards.withdraw(h, "N", [s, s + 1])["moved"]
        c.say(f"  {h} withdraws its parts of N's pots of rounds {s} and {s + 1}: {c.lpt(got)} LPT")
    c.say(f"  N never claims round {s + 2}, in which it was paid no fees")

    to_round(s + 28, minting_from=s - 2)
    refused("Keeper", {"action": "burn_unpaid", "caller": "Keeper", "earned_round": s}, C["Claims"],
            "burnUnpaid(uint256)", s, want="CLAIM_TOO_EARLY")
    out = keeper_once()
    c.check(f"round {s + 28}: lp2-keeper sends no closing burn, round {s}'s window still open", "burned round" in out,
            False)
    for r in range(s + 29, s + 32):
        to_round(r, minting_from=s - 2)
        keeper_once()
    done = burns()
    c.check(f"lp2-keeper burned rounds {s} and {s + 2} once each, after their windows, and nothing for a round with "
            "nothing left", sorted(done), bought_rounds)
    for r in bought_rounds:
        nodes, _, paid, burned = c.words(C["Claims"], "boughtOf(uint256)", r)
        c.check(f"round {r}'s closing burn burned N(R) - paid(R)", (done[r][0], burned), (nodes - paid, 1))
        when = c.current_round(int(done[r][1]["blockNumber"], 16))
        c.check(f"round {r}'s closing burn ran in round {r} + 29, the first after its window", when, r + 29)
    refused("Keeper", {"action": "burn_unpaid", "caller": "Keeper", "earned_round": s}, C["Claims"],
            "burnUnpaid(uint256)", s, want="ALREADY_CLAIMED")

    c.say("\n5. Every figure, read from the chain, beside the calculator's")
    members = {str(r): m for r in sorted(int(lg["topics"][1], 16) for lg in c.logs(C["Claims"], c.ROUND_SHARES))
               if (m := rewards.members_at(r))}
    ordered, views, calc = c.reconcile("At the end of the run", rewards.keeper_steps() + burn_steps(), members,
                                       {"seeded_micro_usdc": seed_usdc})
    c.scan(ordered, ["Claims", "Parameters", "StakeLedger"])
    c.write_case("buyback-split-run", ordered, views, members)
    buyback_case(last_full, genesis)
    measurements(s)
    return c.finish(started, f"a system deployed from {BASE_COMMIT[:12]} took the split by three upgrades with every "
                             "view the same across each apply; each buy burned, sent the treasury and handed Claims "
                             "its amounts, the claims and the share mints paid them out, and the closing burns "
                             "burned the rest; every figure equals the calculator's.")


def buyback_case(last: dict, genesis: int) -> None:
    """The pool's steps up to the last buy that burned all it got, as a
    buyback case, beside the calculator. No LPT was minted before it, so
    the supply then is the genesis supply less what the buys burned."""
    upto = int(last["blockNumber"], 16)
    rows = sorted((row for row in POOL_STEPS if int(row[0]["blockNumber"], 16) <= upto),
                  key=lambda row: (int(row[0]["blockNumber"], 16), int(row[0]["transactionIndex"], 16)))
    run = []
    for i, (rc, action, fields) in enumerate(rows, 1):
        run.append({"step": str(i), "round": str(c.current_round(int(rc["blockNumber"], 16))),
                    "time": str(bb.block_time(rc)), "action": action, **fields})
    pool = C["TestPool"]
    r0, r1, _ = c.words(pool, "getReserves()", block=upto)
    ru, rl = (r0, r1) if bb.usdc_is_0(pool) else (r1, r0)
    final = {"held_micro_usdc": c.call(C["Broker"], "networkHeld()", block=upto), "reserve_usdc_micro_usdc": ru,
             "reserve_lpt_wei": rl, "lpt_supply_wei": c.call(C["TestLPT"], "totalSupply()", block=upto)}
    the_case = bb.case_of("buyback-split-run-buys", genesis, run, final)
    out = c.RUN / "buyback-case.json"
    out.write_text(json.dumps(ledgercase.document(c.VECTORS, [the_case]), indent=1) + "\n")
    c.say(f"  wrote {c.where(out)}: the pool's {len(run)} steps to round {run[-1]['round']}'s buy, the last that "
          f"burned all it got ({sum(1 for x in run if x['action'] == 'buy')} buys), as case buyback-split-run-buys")
    done = subprocess.run([str(c.ROOT / "calculator" / "check"), str(out)], capture_output=True, text=True)
    for line in done.stdout.strip().splitlines()[-2:]:
        c.say(f"  ./calculator/check {c.where(out)}: {line[:150]}{' ...' if len(line) > 150 else ''}")
    c.check("the calculator reproduces the buys' case", done.returncode, 0)


def measurements(s: int) -> None:
    """Per round, N's fees, its emission paid, N(R), paid(R) and what the
    closing burn burned; and what N earned for its equal work in a round
    with a buy and one without."""
    n = ADDR["N"]
    emission = {int(lg["topics"][2], 16): public_upgrade.words_of(lg["data"])[2]
                for lg in c.logs(C["Claims"], c.CLAIMED) if int(lg["topics"][1], 16) == int(n, 16)}
    bought_paid = {int(lg["topics"][2], 16): public_upgrade.words_of(lg["data"])[0]
                   for lg in c.logs(C["Claims"], BOUGHT_CLAIMED) if int(lg["topics"][1], 16) == int(n, 16)}
    burned = {r: v for r, (v, _) in burns().items()}
    c.say("\n  Per round (LPT; fees in USDC): N's fees, N's emission paid, N(R), paid(R), the closing burn")
    c.say(f"  {'round':>5}{'N fees':>14}{'N emission':>26}{'N(R)':>26}{'paid(R)':>26}{'burned':>26}")
    for r in range(s, s + 3):
        nodes, _, paid, _ = c.words(C["Claims"], "boughtOf(uint256)", r)
        c.say(f"  {r:>5}{bb.usdc(c.call(C['Broker'], 'feesOf(uint256,address)', r, n)):>14}"
              f"{c.lpt(emission.get(r, 0)):>26}{c.lpt(nodes):>26}{c.lpt(paid):>26}{c.lpt(burned.get(r, 0)):>26}")
    c.say(f"  N's equal work, {bb.usdc(FACE)} USDC of fees each round:")
    for r, what in ((s, "with a buy"), (s + 1, "with no buy")):
        whole = c.words(C["Claims"], "entitlementOf(address,uint256)", n, r)[1]
        c.say(f"    round {r} ({what}): {bb.usdc(c.call(C['Broker'], 'feesOf(uint256,address)', r, n) // 2)} USDC kept "
              f"of its fees, and {c.lpt(whole)} LPT claimed: {c.lpt(emission.get(r, 0))} emission and "
              f"{c.lpt(bought_paid.get(r, 0))} bought")
    c.check("N's claim for its work in the buy round paid a bought part; its claim for the same work in the round "
            "with no buy paid none",
            bought_paid.get(s, 0) > 0 and bought_paid.get(s + 1, 0) == 0, True)
