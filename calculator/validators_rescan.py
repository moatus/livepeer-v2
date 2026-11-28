"""Validator replay that rescans stake history at every step, for differential tests."""
from reference import MILLION, Parameters, Settings, Operators, integer, median_score

def validators(inputs: dict, parameters: Parameters) -> dict:
    """R-13: calls edit next round seats, never current membership."""
    current, pending, opted = [], [], set()
    votes, observed, refused = {}, [], []
    settings = Settings(parameters, inputs.get("authority"), inputs.get("addresses"))
    operators = Operators()
    previous = 0
    for step in inputs["steps"]:
        r = integer(step["round"])
        if r < previous:
            raise ValueError("validator rounds decrease")
        if r > previous:
            for node in set(current) - set(pending):
                votes.pop(node, None)
            current = pending.copy()
            previous = r
        stakes = {}
        for entry in sorted(inputs["stakes"], key=lambda e: integer(e["from_round"])):
            if integer(entry["from_round"]) <= r:
                stakes.update({n: integer(v) for n, v in entry["stake_wei"].items()})
        node, action = step.get("node"), step["action"]
        code = None
        # R-26: rotation and R-25: parameter changes ride in the same steps.
        if action in ("set_operator", "accept_operator", "announce", "withdraw"):
            if action == "set_operator":
                code = operators.propose(step.get("caller", node), node, step["next"],
                                         node not in inputs.get("unregistered", []))
            elif action == "accept_operator":
                code = operators.accept(step["caller"], node)
            elif action == "announce":
                code, _ = settings.announce(step["caller"], integer(step["group"]), step["values"], r)
            else:
                code = settings.withdraw(step["caller"], integer(step["group"]), r)
            if code:
                refused.append({"step": step["step"], "code": code})
            continue
        # Units: identity precedes node status and amount.
        if (action in ("opt_in", "opt_out", "vote")
                and not operators.may_act(step.get("caller", node), node)):
            refused.append({"step": step["step"], "code": "NOT_AUTHORIZED"})
            continue
        if action == "opt_in" and node in inputs.get("unregistered", []):
            refused.append({"step": step["step"], "code": "NOT_REGISTERED"})
            continue
        if action in ("seat", "opt_in"):
            repeated = node in opted
            if action == "opt_in":
                opted.add(node)
            if action == "opt_in" and repeated:
                continue
            if node not in opted:
                code = "NOT_OPTED_IN"
            elif node not in pending:
                # R-13, R-25: the set size in force in the round the call
                # runs in, never one that can still be withdrawn.
                size = settings.values_at(5, r)[0]
                smallest = min(reversed(pending), key=lambda n: stakes.get(n, 0)) if pending else None
                if not stakes.get(node, 0) or (len(pending) >= size
                        and stakes[node] <= stakes.get(smallest, 0)):
                    code = "STAKE_TOO_LOW"
                else:
                    if len(pending) >= size:
                        pending.remove(smallest)
                    pending.append(node)
                    # R-13: undoing an exit preserves current tenure.
                    # Newcomers stay after current members, in call order.
                    pending.sort(key=lambda n: current.index(n)
                                 if n in current else len(current))
            if action == "opt_in":
                code = None
        elif action in ("opt_out", "unseat"):
            if action == "opt_out":
                opted.discard(node)
            if node in pending and (action == "opt_out" or stakes.get(node, 0) == 0):
                pending.remove(node)
        elif action == "vote":
            value = integer(step["score"])
            if node not in current:
                code = "NOT_VALIDATOR"
            elif value > MILLION:
                code = "SCORE_OUT_OF_RANGE"
            else:
                votes.setdefault(node, {})[step["target"]] = step["score"]
        elif action == "observe":
            target = step["target"]
            standing = {n: v[target] for n, v in votes.items() if target in v}
            observed.append({"step": step["step"], "members": sorted(current),
                             "score": median_score(current, standing)})
        else:
            raise ValueError(f"unknown validator action: {action}")
        if code:
            refused.append({"step": step["step"], "code": code})
    return {"observed": observed, "refused": refused}

