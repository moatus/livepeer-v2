"""A live run's one buy and burn, after the drain, when the file has [buyback].

On the full local deployment the live world runs, as the buyback demo does
(demo/buyback.py): the deployer seeds the test pool with the file's
reserves, a stand-in price and depth; a poke records the pool's first
observation; the chain's next block is set one TWAP interval later; and one
buy spends what the network's share allows (R-16), the Buyback burning what
it bought. What the chain showed is run.json's `buyback`: each step's chain
round and time, each refusal, and the `Bought` event's figures, with the
split in force (the Parameters' group 8) and, when the buy did not burn all
it bought, where the rest went: the `BoughtCredited` event of Claims in the
same transaction (R-28). One buy only: what it leaves held stays held, and
the record says how much.

It reads and sends through the live world's chain helpers (demo/common.py);
record.py checks its figures against the calculator's buyback case.
"""
from __future__ import annotations

import common as c
import buyback as bb  # demo/buyback.py

import scenario

SPLIT = ("burn", "treasury", "validator")
CREDITED = "BoughtCredited(uint256,uint256,uint256,uint256,uint256)"  # indexed round; amount, treasury, validators, nodes
BUYBACK_CUTS = 8  # R-25's group of the split


def split_at(chain_round: int) -> dict[str, int]:
    """The split the Parameters hold in force in a chain round (group 8)."""
    return dict(zip(SPLIT, c.words(c.C["Parameters"], "valuesAt(uint256,uint256)", BUYBACK_CUTS, chain_round)[2:]))


def credited_of(r: dict, chain_round: int, bought: dict) -> dict | None:
    """A buy's `credited`, from Claims' BoughtCredited event in its receipt:
    the treasury's, validators' and nodes' wei; None when the buy handed
    Claims nothing. The event must be of the buy's chain round and hand over
    exactly what was bought and not burned, and its three amounts must sum
    to that (R-28 rule 1)."""
    rest = int(bought["lpt_out_wei"]) - int(bought["burned_wei"])
    if not rest:
        return None
    found = [lg for lg in r["logs"] if lg["address"].lower() == c.C["Claims"].lower() and lg["topics"][0] == c.topic(CREDITED)]
    if not found:
        raise c.Failed(f"the buy in chain round {chain_round} did not burn {rest} wei of what it bought, and Claims"
                       " emitted no BoughtCredited")
    data = found[0]["data"][2:]
    amount, treasury, validators, nodes = (int(data[i * 64:(i + 1) * 64], 16) for i in range(4))
    credited_round = int(found[0]["topics"][1], 16)
    if (len(found), credited_round, amount) != (1, chain_round, rest):
        raise c.Failed(f"the buy in chain round {chain_round}: {len(found)} BoughtCredited event(s), of chain round"
                       f" {credited_round}, handing over {amount} wei; it bought {rest} wei it did not burn")
    if treasury + validators + nodes != rest:
        raise c.Failed(f"the buy in chain round {chain_round}: BoughtCredited hands over {rest} wei, but its treasury's"
                       f" {treasury}, validators' {validators} and nodes' {nodes} wei sum to {treasury + validators + nodes}")
    return {"treasury_wei": str(treasury), "validators_wei": str(validators), "nodes_wei": str(nodes)}


def held() -> int:
    """The network's USDC the Broker holds for the buyback."""
    return c.call(c.C["Broker"], "networkHeld()")


def step(action: str, r: dict, refused: dict | None = None, bought: dict | None = None) -> dict:
    return {"action": action, "chain_round": c.current_round(int(r["blockNumber"], 16)), "time": bb.block_time(r),
            "refused": refused, "bought": bought}


def buy(pool: scenario.Buyback, say=print) -> dict:
    """Seed, poke, wait one interval on the chain's clock, buy: run.json's `buyback`."""
    usdc, lpt_wei = pool.pool_usdc_micro_usdc, pool.pool_lpt * scenario.LPT_WEI
    before = held()
    deployer, tp = c.KEY["deployer"], c.C["TestPool"]
    c.send(deployer, c.C["MockUSDC"], "mint(address,uint256)", tp, usdc)
    c.send(deployer, c.C["TestLPT"], "transfer(address,uint256)", tp, lpt_wei)
    steps = [step("seed", c.send(deployer, tp, "mint(address)", c.ADDR["deployer"]))]
    poked = c.send(deployer, c.C["Buyback"], "poke()", gas=bb.GAS)
    steps.append(step("poke", poked, bb.refusal_of(poked)))
    # The buy's observation is one interval old: the next block is set that far on.
    c.rpc("evm_setNextBlockTimestamp", [steps[-1]["time"] + int(c.PARAMS["buyback_twap_seconds"])])
    r = c.send(deployer, c.C["Buyback"], "buy()", gas=bb.GAS)
    refused = bb.refusal_of(r)
    got = None
    if refused is None:
        got = {k: (int(v) if k.endswith("micro_usdc") else v) for k, v in bb.bought_of(r).items()}
    steps.append(step("buy", r, refused, got))
    credited = credited_of(r, steps[-1]["chain_round"], got) if got else None
    if credited:
        steps[-1]["credited"] = credited
    out = {"pool_usdc_micro_usdc": usdc, "pool_lpt_wei": str(lpt_wei), "split_millionths": split_at(steps[-1]["chain_round"]),
           "held_before_micro_usdc": before, "steps": steps, "held_after_micro_usdc": held()}
    if got:
        said = (f"; of the rest {c.lpt(credited['treasury_wei'])} to the treasury, {c.lpt(credited['validators_wei'])} to"
                f" the validators' V(R) and {c.lpt(credited['nodes_wei'])} to the nodes' N(R)" if credited else "")
        say(f"  buyback: {got['usdc_in_micro_usdc']:,} of the {before:,} micro-USDC the network held bought"
            f" {c.lpt(got['lpt_out_wei'])} LPT, {c.lpt(got['burned_wei'])} burned{said}, in chain round"
            f" {steps[-1]['chain_round']}; {out['held_after_micro_usdc']:,} micro-USDC still held")
    else:
        say(f"  buyback: the buy was refused {refused['code']}; {out['held_after_micro_usdc']:,} micro-USDC still held")
    return out
