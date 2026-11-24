"""
Unit:     exomiser.dataset_inspection.migration_certificate
Layer:    core (pure; no I/O, no process, no clock)
Purpose:  Adjudicate two engines' readings of the same allele records -- the era's own decoder over the
          original store, the pinned engine over the migrated one -- and classify every difference as a
          loss, a fabrication, a disagreement, or a difference the converter declared in advance.
Contract: **This unit decides nothing about meaning.** Both readings arrive as lines already decoded by
          the engines themselves; what is computed here is the set algebra between them and the
          classification of each asymmetry. A value present on the legacy side alone is a loss unless it
          was declared absent by the target format; a value present on the pinned side alone is a
          fabrication, which is never tolerated; the same source with different text is a disagreement.

          **Equality is exact, on the decimal both engines print.** A tolerance would hide the one error
          class that matters most and is least visible -- a unit change, where every value is wrong by a
          constant factor and every value is still plausible.

          **A rename between engine versions is not a finding, and is never inferred from a name.** The
          two engines' own legacy-key tables, joined on the key, say which source they call by different
          names; `aliases` computes that join and nothing else. Without it a renamed source appears twice
          in a certificate, lost under its old name and invented under its new one, which is
          indistinguishable from the real thing it is not.

          **The readings must describe the same records in the same order.** Both decoders select by
          position in key order, so line n is the same variant on both sides; a mismatch anywhere, or one
          reading longer than the other, means the two selections were not the same set and no verdict
          about values can be drawn from them. That is an error, not a finding.

          **A translation the target engine's own parser performs is declared, not hidden.** ClinVar's
          review status is a string in the old schema and an enum here, and the vendor's own
          `parseReviewStatus` maps two distinct ClinVar statuses -- "no assertion provided" and "no
          assertion criteria provided" -- onto one enum value. Using that parser is right, because the
          mapping must be the vendor's and not ours; pretending the two readings agree is not. Such a
          pair is classified as `DECLARED_TRANSLATION` and carries its own count into the certificate,
          where a reader can see the conflation and how often it occurred. The **star rating is still
          compared strictly**, because that is what Exomiser weights ClinVar evidence by: a translation
          that moved a record's star rating would be a scoring change and is a disagreement whatever
          the parser says.

          A line is `key<TAB>rsId<TAB>F:...<TAB>P:...<TAB>C:...`, where a value field is `-` or
          `SOURCE=value` pairs separated by commas, and the ClinVar field is `-` or
          `primary/review/stars/alleleId/variationId`. The review status is compared after upper-casing
          and collapsing non-alphanumerics, because one engine returns a string where the other returns
          an enum, and that normalisation is named here rather than applied silently.
"""

from __future__ import annotations

import re
from itertools import zip_longest
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

def FairbenchError(code, message, context):
    return ValueError({"code": code, "message": message, "context": context})

LOSS = "loss"
FABRICATION = "fabrication"
DISAGREEMENT = "disagreement"
DECLARED = "declared_absent_by_format"
DECLARED_TRANSLATION = "declared_vendor_translation"
TOLERATED = (DECLARED, DECLARED_TRANSLATION)
FIELDS = 5
CLINVAR_PARTS = 5
NOT_ALPHANUMERIC = re.compile(r"[^A-Z0-9]+")


@dataclass(frozen=True)
class Finding:
    """One kind of difference, how often it occurred, and the first record that showed it."""

    kind: str
    field: str
    source: str
    records: int
    example_key: str
    example_legacy: str
    example_pinned: str

    def row(self) -> dict:

        return {"kind": self.kind, "field": self.field, "source": self.source,
                "records": self.records, "example_key": self.example_key,
                "example_legacy": self.example_legacy, "example_pinned": self.example_pinned}


def aliases(legacy_table: Mapping[str, str], pinned_table: Mapping[str, str]) -> dict[str, str]:
    """The legacy-side source names that the pinned engine calls something else, by its name for them."""

    return {held: pinned_table[key] for key, held in legacy_table.items()
            if key in pinned_table and pinned_table[key] != held}


def compare(legacy: Iterable[str], pinned: Iterable[str], allowed: Iterable[str],
            renames: Mapping[str, str] | None = None,
            translations: Mapping[str, str] | None = None) -> tuple[list[Finding], int]:
    """Every difference between the two readings, classified, with the records compared.

    `translations` is the target engine's own reading of a legacy review-status string, normalised on
    both sides: a pair it names is a declared translation rather than a disagreement.
    """
    declared = set(allowed)
    renamed = dict(renames or {})
    translated = {normalised(text): normalised(name) for text, name in (translations or {}).items()}
    found: dict[tuple[str, str, str], list] = {}
    left, right = iter(legacy), iter(pinned)
    compared = 0

    # zip_longest, not zip: zip pulls from the first iterator before it learns the second has ended, so
    # a legacy reading one line longer than the pinned one would have that line read and discarded, and
    # a different selection would pass as an agreement.
    for number, (one, two) in enumerate(zip_longest(left, right), start=1):
        if one is None or two is None:
            raise FairbenchError("external_data_invalid", "one reading carries records the other does "
                                                          "not, so they did not select the same set",
                                 {"side": "pinned" if one is None else "legacy", "line": number,
                                  "compared": compared,
                                  "first_extra": (two if one is None else one).rstrip("\n")[:120]})

        first, second = _fields(one, number, "legacy"), _fields(two, number, "pinned")

        if first[0] != second[0]:
            raise FairbenchError("external_data_invalid", "the two readings describe different variants "
                                                          "at the same position, so they cannot be "
                                                          "compared",
                                 {"line": number, "legacy": first[0], "pinned": second[0]})

        compared += 1

        if first[1] != second[1]:
            _note(found, DISAGREEMENT, "rsId", "rsId", first[0], first[1], second[1])

        for field, index in (("frequency", 2), ("pathogenicity", 3)):
            _values(found, field, first[0], first[index], second[index], declared, renamed)

        _clinvar(found, first[0], first[4], second[4], translated)

    if compared == 0:
        raise FairbenchError("external_data_invalid", "the readings are empty, so nothing was compared",
                             {"compared": 0})

    return [_finding(key, held) for key, held in sorted(found.items())], compared


def refused(findings: Iterable[Finding]) -> list[Finding]:
    """The findings that refuse a migration: everything that was not declared beforehand."""

    return [finding for finding in findings if finding.kind not in TOLERATED]


# -- unit ----------------------------------------------------------------------------------------------------


def _fields(line: str, number: int, side: str) -> list[str]:
    parts = line.rstrip("\n").split("\t")

    if len(parts) != FIELDS:
        raise FairbenchError("external_data_invalid", "a decoded line does not carry the five fields a "
                                                      "reading has",
                             {"line": number, "side": side, "fields": len(parts), "text": line[:120]})

    return parts


def _values(found: dict, field: str, key: str, left: str, right: str, declared: set[str],
            renamed: Mapping[str, str]) -> None:
    """Compare one field's source-to-value map, the legacy side put into the pinned vocabulary first."""
    one = {renamed.get(source, source): value for source, value in _parsed(left).items()}
    two = _parsed(right)

    for source in sorted(set(one) | set(two)):
        held, got = one.get(source), two.get(source)

        if held == got:
            continue

        if got is None:
            _note(found, DECLARED if source in declared else LOSS, field, source, key, held, "-")

            continue

        if held is None:
            _note(found, FABRICATION, field, source, key, "-", got)

            continue

        _note(found, DISAGREEMENT, field, source, key, held, got)


def _clinvar(found: dict, key: str, legacy_field: str, pinned_field: str,
             translated: Mapping[str, str] | None = None) -> None:
    left, right = _body(legacy_field), _body(pinned_field)

    if left == "-" and right == "-":

        return

    if left == "-" or right == "-":
        _note(found, FABRICATION if left == "-" else LOSS, "clinvar", "CLINVAR", key, left, right)

        return

    one, two = left.split("/"), right.split("/")

    if len(one) != CLINVAR_PARTS or len(two) != CLINVAR_PARTS:
        raise FairbenchError("external_data_invalid", "a ClinVar field is not "
                                                      "primary/review/stars/alleleId/variationId",
                             {"legacy": left, "pinned": right})

    for position, name in ((0, "primary_interpretation"), (2, "star_rating"), (3, "allele_id")):
        if one[position] != two[position]:
            _note(found, DISAGREEMENT, "clinvar", name, key, one[position], two[position])

    left_status, right_status = normalised(one[1]), normalised(two[1])

    if left_status != right_status:
        # A pair the target engine's own parser produces is a translation it performs, not a value
        # this migration chose. It is recorded with its count rather than passed over, because the
        # vendor's parser conflates two ClinVar statuses and a certificate that hid that would be
        # claiming an agreement that does not exist.
        declared = (translated or {}).get(left_status) == right_status
        _note(found, DECLARED_TRANSLATION if declared else DISAGREEMENT, "clinvar", "review_status",
              key, one[1], two[1])

    # variationId is a field the legacy schema does not have, so the legacy side always prints "-" and a
    # value on the pinned side came from nowhere these bytes carry.
    if two[4] != "-":
        _note(found, FABRICATION, "clinvar", "variation_id", key, one[4], two[4])


def _note(found: dict, kind: str, field: str, source: str, key: str, left: str, right: str) -> None:
    held = found.setdefault((kind, field, source), [0, key, left, right])
    held[0] += 1


def _finding(key: tuple[str, str, str], held: list) -> Finding:
    kind, field, source = key

    return Finding(kind=kind, field=field, source=source, records=held[0], example_key=held[1],
                   example_legacy=held[2], example_pinned=held[3])


def _parsed(field: str) -> dict[str, str]:
    body = _body(field)

    if body == "-":

        return {}

    found = {}

    for item in body.split(","):
        name, _, value = item.partition("=")
        found[name] = value

    return found


def _body(field: str) -> str:
    """A decoded field without its one-letter kind prefix."""

    return field.split(":", 1)[1] if ":" in field else field


def normalised(status: str) -> str:
    """One engine returns a review status as a string, the other as an enum; this is the shared form."""

    return NOT_ALPHANUMERIC.sub("_", status.upper()).strip("_")
