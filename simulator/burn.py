"""A live run's one buy and burn, after the drain, when the file has [buyback].

On the full local deployment the live world runs, as the buyback demo does
(demo/buyback.py): the deployer seeds the test pool with the file's
reserves, a stand-in price and depth; a poke records the pool's first
observation; the chain's next block is set one TWAP interval later; and one
buy spends what the network's share allows (R-16), the Buyback burning what
it bought. What the chain showed is run.json's `buyback`: each step's chain
round and time, each refusal, and the `Bought` event's figures. One buy only:
what it leaves held stays held, and the record says how much.

It reads and sends through the live world's chain helpers (demo/common.py);
record.py checks its figures against the calculator's buyback case.
"""
from __future__ import annotations

import common as c
import buyback as bb  # demo/buyback.py

import scenario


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
    out = {"pool_usdc_micro_usdc": usdc, "pool_lpt_wei": str(lpt_wei),
           "split_millionths": {k: int(c.PARAMS[f"buyback_{k}_ppm"]) for k in ("burn", "treasury", "validator")},
           "held_before_micro_usdc": before, "steps": steps, "held_after_micro_usdc": held()}
    if got:
        say(f"  buyback: {got['usdc_in_micro_usdc']:,} of the {before:,} micro-USDC the network held bought"
            f" {c.lpt(got['lpt_out_wei'])} LPT, {c.lpt(got['burned_wei'])} burned, in chain round"
            f" {steps[-1]['chain_round']}; {out['held_after_micro_usdc']:,} micro-USDC still held")
    else:
        say(f"  buyback: the buy was refused {refused['code']}; {out['held_after_micro_usdc']:,} micro-USDC still held")
    return out
