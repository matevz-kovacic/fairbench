"""Scientific endpoint checks against explicit orderings, not sampled ties."""

import math
import unittest
from dataclasses import replace
from datetime import date
from itertools import permutations

from . import Measurement, metrics, ranking
from .test_measurements import patient, intervals, planning


def measurement(scores, truth="0"):
    job = planning.build([patient()], intervals(), date(2020, 3, 31))["jobs"][0]
    candidates = [{"id": str(index), "score": score, "identifiers": {"entrez_id": str(index)}}
                  for index, score in enumerate(scores)]

    return Measurement(**job, **ranking.evaluate(candidates, {"entrez_id": truth}))


class TieCreditTests(unittest.TestCase):
    def test_ten_genes_tied_first(self):
        record = measurement([0.0] * 10)
        self.assertEqual(metrics.credits(record), {"top1_credit": .1, "top3_credit": .3, "top10_credit": 1.0})
        self.assertEqual((record.correct_gene_rank, record.higher_score_count, record.tied_score_count), (1, 0, 10))

    def test_group_crossing_the_cutoff(self):
        record = measurement([1, 2, 2, 1, 1, 1])
        self.assertEqual(metrics.credits(record), {"top1_credit": 0.0, "top3_credit": .25, "top10_credit": 1.0})

    def test_fraction_equals_exhaustive_ordering_and_bounds(self):
        for higher in range(4):
            for tied in range(1, 6):
                record = measurement([1] * tied + [2] * higher)
                orders = list(permutations(range(tied)))

                for k in range(1, higher + tied + 2):
                    successes = [higher + order.index(0) + 1 <= k for order in orders]

                    with self.subTest(higher=higher, tied=tied, k=k):
                        self.assertAlmostEqual(metrics.credit(record, k), sum(successes) / len(orders))
                        self.assertEqual(metrics.credit(record, k, policy="best"), float(any(successes)))
                        self.assertEqual(metrics.credit(record, k, policy="worst"), float(all(successes)))

    def test_untied_and_absent_genes(self):
        self.assertEqual(metrics.credits(measurement([1, 2, 3])), {"top1_credit": 0, "top3_credit": 1, "top10_credit": 1})

        for scores in ([], [1, 2]):
            record = measurement(scores, "missing")
            self.assertEqual(metrics.credits(record), {"top1_credit": 0, "top3_credit": 0, "top10_credit": 0})
            self.assertEqual(record.tied_score_count, 0)

    def test_native_precision_is_not_rounded_or_given_an_epsilon(self):
        record = measurement([1, math.nextafter(1.0, math.inf)])
        self.assertEqual((record.higher_score_count, record.tied_score_count), (1, 1))
        self.assertEqual(metrics.credit(record, 1), 0)

    def test_candidate_order_and_names_do_not_resolve_a_tie(self):
        for truth in ("0", "1", "2"):
            self.assertEqual(metrics.credit(measurement([.5, .5, .5], truth), 1), 1 / 3)

    def test_missing_counts_are_not_assumed_to_mean_no_tie(self):
        record = measurement([1, 1])

        for changes in ({"tied_score_count": None}, {"higher_score_count": None},
                        {"tied_score_count": 0}, {"tied_score_count": 3}, {"tied_score_count": True}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(record, **changes)

    def test_failures_cannot_enter_the_accuracy_denominator(self):
        failed = replace(measurement([1]), outcome="failed", correct_gene_rank=None,
                         candidate_count=None, higher_score_count=None, tied_score_count=None)
        self.assertEqual(metrics.credits(failed), {"top1_credit": None, "top3_credit": None, "top10_credit": None})

        with self.assertRaisesRegex(ValueError, "denominator"):
            metrics.accuracy([failed], 1)

        self.assertIsNone(metrics.accuracy([], 1))
        self.assertEqual(metrics.accuracy([measurement([1, 1]), measurement([1])], 1), 75)

    def test_invalid_scores_and_ambiguous_truth_fail(self):
        for score in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                measurement([score])

        candidates = [{"id": name, "score": 1, "identifiers": {"entrez_id": "truth"}} for name in ("a", "b")]

        with self.assertRaisesRegex(ValueError, "Multiple candidates"):
            ranking.evaluate(candidates, {"entrez_id": "truth"})

    def test_invalid_threshold_or_policy(self):
        record = measurement([1])

        for k in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                metrics.credit(record, k)

        with self.assertRaises(ValueError):
            metrics.credit(record, 1, policy="alphabetical")
