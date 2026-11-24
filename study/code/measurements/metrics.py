"""Expected Top-k credit and sensitivity bounds for the main experiment."""

import math


THRESHOLDS = (1, 3, 10)
POLICIES = ("fractional", "best", "worst")
RULE = "fractional_ties_v1"
CREDIT_COLUMNS = tuple(f"top{k}_credit" for k in THRESHOLDS)


def credit(measurement, k, *, policy="fractional"):
    """Average over every ordering of the tie group without sampling an order."""
    if type(k) is not int or k < 1:
        raise ValueError("A Top-k threshold must be a positive integer")

    if policy not in POLICIES:
        raise ValueError("Unknown tie policy: " + str(policy))

    match measurement.outcome:
        # Review note: Execution failure is not a wrong answer
        # A failed process supplies no interpretable prediction. Keep it null;
        # a completed run that omits the causal candidate instead earns zero credit.
        # accuracy() rejects unresolved failures rather than shrinking its denominator.
        case "failed":
            return None

        case "not_ranked":
            return 0.0

        case "ranked":
            higher, tied = measurement.higher_score_count, measurement.tied_score_count

            match policy:
                case "fractional":
                    return min(1.0, max(0.0, (k - higher) / tied))

                case "best":
                    return float(higher < k)

                case "worst":
                    return float(higher + tied <= k)

        case _:
            raise ValueError("Unknown measurement outcome")


def credits(measurement):
    return {f"top{k}_credit": credit(measurement, k) for k in THRESHOLDS}


def accuracy(measurements, k, *, policy="fractional"):
    values = [credit(measurement, k, policy=policy) for measurement in measurements]

    if any(value is None for value in values):
        raise ValueError("Execution errors cannot enter an accuracy denominator")

    return 100 * math.fsum(values) / len(values) if values else None
