"""
Unit:     exomiser.dataset_inspection.engine_output
Layer:    core
Purpose:  Read what the engine wrote, by the rules the engine wrote it with. One decoder, used both to
          judge an output complete and to take scores from it, so a record can never be acceptable to
          one reader and malformed to the other.
Contract: Pure over the text lines of one output.

          **An omitted score is zero, not a missing field.** Exomiser's JSON writer sets
          `JsonInclude.Include.NON_DEFAULT`, so a score of 0.0 is not serialised at all. Across one
          37-case pilot state, 64 of 11,280 gene records omit `combinedScore`, 814 omit `variantScore`
          and 2,552 omit `priorityScore`. Requiring the key present rejects valid output -- it rejected
          17 of those 37 cases -- so every numeric score is decoded with the serializer's own default.

          **An identity is required and a score must be a number.** Omission carries meaning only where
          the default is meaningful. A record with no usable gene identity cannot be ranked, a null
          `geneIdentifier`, a non-finite score and a gene appearing twice in one output are each a defect
          in the output rather than a value to carry forward, and each is reported as a problem.

          Problems are returned, never raised: the caller decides whether a malformed output is a refused
          run or a line to drop, and the pilot refuses the run.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Iterable

SCORES = ("combinedScore", "priorityScore", "variantScore", "pValue")
HIPHIVE = "HIPHIVE_PRIORITY"


@dataclass(frozen=True)
class GeneScore:
    """One gene as the engine ranked it, with every score at the precision it wrote."""

    symbol: str
    ensembl_id: str
    entrez_id: str
    combined: float
    phenotype: float
    variant: float
    p_value: float
    hiphive: float
    ppi: float

    @property
    def identity(self) -> str:
        """What this gene is, preferring the key the rest of the project joins on."""

        return self.ensembl_id or self.entrez_id or self.symbol


def decode(line: str) -> tuple[GeneScore | None, str]:
    """One output line as a gene, or the reason it is not one."""
    try:
        record = json.loads(line, parse_constant=_refuse_constant)
    except _NotANumber as problem:
        return None, f"a score is {problem.name}, which is not a number"
    except ValueError as problem:
        return None, f"not JSON: {str(problem)[:100]}"

    if not isinstance(record, dict):
        return None, f"a {type(record).__name__}, not a gene record"

    if "geneIdentifier" in record and not isinstance(record.get("geneIdentifier"), dict):
        return None, "geneIdentifier is present and is not a gene identifier"

    identifier = record.get("geneIdentifier") or {}
    symbol = record.get("geneSymbol") or identifier.get("geneSymbol") or ""
    ensembl = identifier.get("ensemblId") or ""
    entrez = str(identifier.get("entrezId") or "")
    if not (symbol or ensembl or entrez):
        return None, "the record carries no gene identity"

    scores, problem = _scores(record)
    if problem:
        return None, problem

    hiphive = (record.get("priorityResults") or {}).get(HIPHIVE) or {}
    extra, problem = _scores(hiphive, keys=("score", "ppiScore"))
    if problem:
        return None, f"the hiphive result: {problem}"

    return GeneScore(symbol=symbol, ensembl_id=ensembl, entrez_id=entrez,
                     combined=scores["combinedScore"], phenotype=scores["priorityScore"],
                     variant=scores["variantScore"], p_value=scores["pValue"],
                     hiphive=extra["score"], ppi=extra["ppiScore"]), ""


def read(lines: Iterable[str]) -> tuple[tuple[GeneScore, ...], tuple[str, ...]]:
    """Every gene in one output, in the order the engine wrote them, and every problem found."""
    genes, problems, seen = [], [], set()

    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue

        gene, problem = decode(line)
        if problem:
            problems.append(f"line {number}: {problem}")

            continue

        if gene.identity in seen:
            problems.append(f"line {number}: {gene.identity} is ranked twice in one output")

            continue

        seen.add(gene.identity)
        genes.append(gene)

    if not genes and not problems:
        problems.append("the output holds no gene record")

    return tuple(genes), tuple(problems)


# -- unit ----------------------------------------------------------------------------------------------------


class _NotANumber(ValueError):
    """A JSON constant where a number belongs: `NaN`, `Infinity`, `-Infinity`."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _refuse_constant(name: str):
    raise _NotANumber(name)


def _scores(record: dict, keys: tuple[str, ...] = SCORES) -> tuple[dict[str, float], str]:
    """Each score, with the serializer's default where it was omitted, refusing anything not a number."""
    found = {}

    for key in keys:
        value = record.get(key, 0.0)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return {}, f"{key} is {value!r}, not a number"

        if not math.isfinite(value):
            return {}, f"{key} is {value!r}, which is not a finite number"

        found[key] = float(value)

    return found, ""
