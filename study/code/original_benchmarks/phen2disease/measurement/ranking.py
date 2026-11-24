"""
Unit: original_benchmarks.phen2disease.measurement.ranking
Layer: Core
Purpose: Record deterministic ranks and tie-aware retrieval endpoints.
Contract: Missing targets are failures. Numerical ties retain best/worst bounds;
          no arbitrary order is presented as the unavailable original paper order.
"""

import math

from original_benchmarks.metrics import success


def rank(scores, target):
    if not all(math.isfinite(value) for value in scores.values()):
        raise ValueError("Nonfinite diagnostic score")

    if target not in scores:
        return {"present": False, "score": None, "rank": None, "best": None, "worst": None,
                "tie_count": 0, "candidate_count": len(scores)}

    score = scores[target]
    higher = sum(value > score + 1e-12 for value in scores.values())
    tied = sorted(key for key, value in scores.items() if abs(value - score) <= 1e-12)

    return {"present": True, "score": score, "rank": higher + tied.index(target) + 1,
            "best": higher + 1, "worst": higher + len(tied), "tie_count": len(tied), "candidate_count": len(scores)}

