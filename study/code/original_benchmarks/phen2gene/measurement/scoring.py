"""
Unit: original_benchmarks.phen2gene.measurement.scoring
Layer: Adapter
Purpose: Execute pinned native scorer functions with bounded read-only inputs.
Contract: Preserve author iteration order and ranking, report ties, and retain
          absent causal genes as failed retrievals. Never correct truth labels.
"""

import contextlib
import csv
import hashlib
import io
import json
import math
import statistics
import zipfile


REPLAY_TOLERANCE = 0.00000051
# The authors encode an absent causal gene as rank 1000 in candidate backgrounds.
ABSENT_RANK = 1000


class Scorer:
    def __init__(self, source):
        with zipfile.ZipFile(source) as archive:
            self.sources = {name: archive.read(next(path for path in archive.namelist() if path.endswith("/lib/" + name + ".py"))).decode()
                            for name in ("calculation", "weight_assignment")}
            self.outdated = {path.split("/lib/", 1)[1]: archive.read(path).decode()
                            for path in archive.namelist() if "/lib/outdated_HP/" in path and not path.endswith("/")}

    def released(self, patient, archive):
        def opened(path, mode="r"):
            relative = _relative(path, mode)

            try:
                return io.StringIO(self.outdated[relative] if relative in self.outdated else archive.read(relative).decode())

            except KeyError:
                raise FileNotFoundError(relative) from None

        assign = self._function("weight_assignment", "assign", opened)
        weights, log = {}, io.StringIO()

        with contextlib.redirect_stdout(log):
            for term in patient["terms"]:
                weight, replacement = assign(term, "sk")

                if weight > 0:
                    weights[replacement or term.replace(":", "_")] = weight

        return self._calculate(opened, weights), weights, log.getvalue()

    def rebuilt(self, patient, terms):
        weights = {term.replace(":", "_"): terms[term]["weight"] for term in patient["terms"] if terms[term]["weight"] > 0}

        def opened(path, mode="r"):
            relative = _relative(path, mode)

            if not relative.startswith("Knowledgebase/") or not relative.endswith(".candidate_gene_list"):
                raise ValueError("Unexpected native scorer access: " + path)

            term = relative.split("/")[1].split(".")[0].replace("_", ":")

            return io.StringIO(terms[term]["table"])

        return self._calculate(opened, weights), weights

    def _calculate(self, opened, weights):
        return self._function("calculation", "calc", opened)(weights, False, False, False)

    def _function(self, module, function, opened):
        namespace = {"open": opened}
        exec(compile(self.sources[module], "pinned-phen2gene/" + module + ".py", "exec"), namespace)

        return namespace[function]


def _relative(path, mode):
    if mode != "r" or not path.startswith("./lib/") or ".." in path.split("/"):
        raise ValueError("Unexpected native scorer access: " + path)

    return path.removeprefix("./lib/")


def ranks(scores, truth, backgrounds):
    if any(not math.isfinite(row[1]) for row in scores.values()):
        raise ValueError("Nonfinite Phen2Gene candidate score")

    ordered = sorted(scores, key=lambda gene: scores[gene][1], reverse=True)
    actual = next((gene for gene in ordered if scores[gene][0] == truth), None)
    full = ordered.index(actual) + 1 if actual is not None else None
    replicates, ties = [], []

    for background in backgrounds:
        candidates = [gene for gene in ordered if scores[gene][0] in background or gene == actual]
        replicates.append(candidates.index(actual) + 1 if actual is not None else ABSENT_RANK)
        ties.append(_bounds(scores, actual, candidates))

    return {"full_rank": full, "candidate_count": len(ordered), "truth_present": actual is not None,
            "candidate_set_ranks": replicates, "paper_rank": round(statistics.median(replicates)),
            "paper_tie_best": round(statistics.median(pair[0] for pair in ties)),
            "paper_tie_worst": round(statistics.median(pair[1] for pair in ties)),
            "full_tie_bounds": _bounds(scores, actual, ordered),
            "truth_status": scores[actual][2] if actual is not None else None}


def _bounds(scores, actual, candidates):
    if actual is None:
        return [ABSENT_RANK, ABSENT_RANK]

    value = scores[actual][1]
    tied = lambda gene: math.isclose(scores[gene][1], value, rel_tol=1e-12, abs_tol=1e-12)
    higher = sum(scores[gene][1] > value and not tied(gene) for gene in candidates)

    return [higher + 1, higher + sum(tied(gene) for gene in candidates)]


def verify_released(scores, patient, archive):
    member = "p2goutput/" + patient["patient_id"].split("/", 1)[1] + "/output_file.associated_gene_list"
    raw = archive.read(member)
    original = list(csv.DictReader(io.StringIO(raw.decode()), delimiter="\t"))

    if any(not math.isfinite(row[1]) for row in scores.values()) or any(not math.isfinite(float(row["Score"])) for row in original):
        raise ValueError("Nonfinite released reference score")
    ordered = sorted(scores, key=lambda gene: scores[gene][1], reverse=True)
    peak = scores[ordered[0]][1] if ordered else 1.0
    same = ordered == [int(row["ID"]) for row in original]
    difference = max((abs(scores[int(row["ID"])][1] / peak - float(row["Score"]))
                      for row in original if int(row["ID"]) in scores), default=0.0)

    return {"same_entire_ranking": same, "maximum_normalized_score_difference": difference, "output_member": member,
            "deposited_output_sha256": hashlib.sha256(raw).hexdigest(), "compared_candidates": len(original),
            "replayed_candidates": len(ordered), "score_tolerance": REPLAY_TOLERANCE,
            "replayed_output_sha256": hashlib.sha256(json.dumps([(gene, scores[gene]) for gene in ordered]).encode()).hexdigest()}


def replay_matches(check):
    difference = check["maximum_normalized_score_difference"]

    if type(check["same_entire_ranking"]) is not bool or type(difference) not in (int, float) or not math.isfinite(difference) or difference < 0:
        raise ValueError("Invalid released replay comparison evidence")

    return check["same_entire_ranking"] and difference <= REPLAY_TOLERANCE


def replay_exclusion(planned, check):
    matches = replay_matches(check)

    return planned or (None if matches else "released_reference_replay_mismatch")
