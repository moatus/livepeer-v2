"""Candidate buy-and-bond: fee-weighted ordinary self bonds."""
from reference import network_share_held


def hold(ledger, node, amount):
    network_share_held(ledger, node, amount)
    if not hasattr(ledger, "owed"):
        ledger.owed = {}
    ledger.owed[node] = ledger.owed.get(node, 0) + amount


def place(taken, ledger=None, spent=0, held=0, record=None):
    if ledger is None:
        return 0
    owed = getattr(ledger, "owed", {})
    total = sum(owed.values())
    bonded = record.setdefault("bonded_wei", {})
    allocated = 0
    for node, weight in owed.items():
        if weight:
            amount = taken * weight // total
            ledger.lpt.bal[node] += amount
            ledger.lpt.act({"action": "bond", "node": node, "holder": node,
                            "amount_wei": str(amount)}, ledger.payouts, ledger.fees, [])
            bonded[node] = bonded.get(node, 0) + amount
            allocated += amount
        owed[node] -= weight * spent // held if held else 0
    ledger.lpt.bal["Treasury"] += taken - allocated
    return 0


STEPS = {"network-share-held": hold, "burn-share-placed": place}
