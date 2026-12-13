"""Offline, synthetic journey-policy optimizer. No SDK credentials required."""
from copy import deepcopy
from math import isfinite
from random import Random


CHANNELS = ("none", "email", "push")
STAGES = ("welcome", "renewal", "inactive")


def evaluate(policy, rows):
    """Expected synthetic outcome minus contact cost, subject to consent and eligibility."""
    if not rows or set(policy) != set(STAGES):
        raise ValueError("Invalid policy or empty dataset")
    if any(channel not in CHANNELS for channel in policy.values()):
        raise ValueError("Unknown channel")
    benefit = cost = contacts = 0
    for row in rows:
        channel = policy[row["stage"]]
        if (not row["consent"] or channel == "none"
                or channel not in row["eligible"] or row["remaining_contacts"] <= 0):
            continue
        probability = row["probability"][channel]
        price = row["cost"][channel]
        if not isfinite(probability) or not 0 <= probability <= 1:
            raise ValueError("Invalid probability")
        if not isfinite(price) or price < 0:
            raise ValueError("Invalid cost")
        benefit += probability
        cost += price
        contacts += 1
    return {"objective": (benefit - 0.25 * cost) / len(rows),
            "expected_conversions": benefit, "cost": cost, "contacts": contacts}


def optimize(baseline, training, holdout, *, iterations=24, budget=24, seed=7):
    """Learn which single-stage policy transformations produce useful improvements."""
    if not isinstance(iterations, int) or not isinstance(budget, int) or min(iterations, budget) < 1:
        raise ValueError("Positive integer iteration and evaluation limits required")
    rng = Random(seed)
    operators = [(stage, channel) for stage in STAGES for channel in CHANNELS]
    stats = {op: {"trials": 0, "reward": 0.0} for op in operators}
    best = deepcopy(baseline)
    initial = evaluate(best, training)
    current = initial
    history = []
    for i in range(min(iterations, budget)):
        unexplored = [op for op in operators if not stats[op]["trials"]]
        if unexplored:
            op = unexplored[0]
        elif rng.random() < 0.2:
            op = rng.choice(operators)
        else:
            op = max(operators, key=lambda k: stats[k]["reward"] / stats[k]["trials"])
        candidate = dict(best)
        candidate[op[0]] = op[1]
        result = evaluate(candidate, training)
        improvement = result["objective"] - current["objective"]
        stats[op]["trials"] += 1
        stats[op]["reward"] += max(0.0, improvement)
        accepted = improvement > 1e-12
        if accepted:
            best, current = candidate, result
        history.append({"iteration": i + 1, "operator": list(op),
                        "objective": result["objective"], "accepted": accepted})
    # The holdout is not used to choose operators or candidates.
    before = evaluate(baseline, holdout)
    after = evaluate(best, holdout)
    return {"schema_version": 1, "baseline": deepcopy(baseline), "candidate": best,
            "training": {"baseline": initial, "candidate": current},
            "holdout": {"baseline": before, "candidate": after},
            "recommended": (current["objective"] > initial["objective"] + 1e-12
                            and after["objective"] > before["objective"] + 1e-12),
            "approval_required": True, "history": history,
            "operator_statistics": [{"stage": op[0], "channel": op[1], **stats[op]}
                                    for op in operators]}


def fixture(seed):
    """Independent seeded synthetic cohorts; not a causal estimate of customer outcomes."""
    rng = Random(seed)
    rows = []
    for i in range(90):
        stage = STAGES[i % len(STAGES)]
        rows.append({"stage": stage, "consent": i % 7 != 0,
                     "eligible": ["email"] if i % 5 == 0 else ["email", "push"],
                     "remaining_contacts": int(i % 11 != 0),
                     "probability": {"email": (0.02 if stage == "inactive" else 0.15)
                                     + rng.uniform(0, 0.03),
                                     "push": (0.55 if stage == "renewal" else 0.06)
                                     + rng.uniform(0, 0.03)},
                     "cost": {"email": 0.20, "push": 0.10}})
    return rows


def demo():
    return optimize(dict.fromkeys(STAGES, "email"), fixture(1), fixture(2))


if __name__ == "__main__":
    import json
    print(json.dumps(demo(), indent=2))
