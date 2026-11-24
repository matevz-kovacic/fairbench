"""Unit tests of layer 2, Analysis E. Synthetic rows only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

import analysis_e as layer
import fresh_analysis as main


def pairs(before, after, publication=lambda index: "PMID:%d" % (index % 3 + 1)):
    rows = []
    for index in range(6):
        row = dict(patient_id="P%d" % index, publication_cluster=publication(index))
        for k in main.KS:
            row["top%d_credit_baseline" % k] = before(index)
            row["top%d_credit_latest" % k] = after(index)
        rows.append(row)
    return pd.DataFrame(rows)


class BetweenTools(unittest.TestCase):
    def systems(self):
        everything = {system: pairs(lambda index: 0.0, lambda index: 1.0) for system in main.SYSTEMS}
        everything[main.SYSTEMS[1]] = pairs(lambda index: 0.0, lambda index: 0.0)              # never credited
        everything[main.SYSTEMS[2]] = pairs(lambda index: 0.5, lambda index: 0.5 if index % 2 else 1.0)
        return everything

    def test_paired_differences_and_their_intervals(self):
        members = ["P%d" % index for index in range(6)]
        rows = layer.between_tools(self.systems(), members, "synthetic")
        self.assertEqual(len(rows), 2 * (4 * 3 + 6 * 3))
        key = lambda row: (row["state"], row["comparison"], row["system_a"], row["system_b"], row["top_k"])
        cell = {key(row): row for row in rows}
        first, second, third, fourth = main.SYSTEMS
        final = cell[("final", "difference", first, second, 1)]
        self.assertEqual((final["difference_pp"], final["ci_low_pp"], final["ci_high_pp"], final["n"], final["publications"]), (100.0, 100.0, 100.0, 6, 3))
        same = cell[("final", "difference", first, fourth, 1)]                                   # two identical systems
        self.assertEqual((same["difference_pp"], same["ci_low_pp"], same["ci_high_pp"]), (0.0, 0.0, 0.0))
        early = cell[("historical", "difference", first, third, 1)]
        self.assertEqual(early["difference_pp"], -50.0)
        mixed = cell[("final", "difference", first, third, 1)]
        self.assertAlmostEqual(mixed["difference_pp"], 25.0)
        self.assertLessEqual(mixed["ci_low_pp"], mixed["difference_pp"])
        self.assertLessEqual(mixed["difference_pp"], mixed["ci_high_pp"])
        self.assertEqual(cell[("final", "accuracy", second, "", 1)]["a_percent"], 0.0)

    def test_a_subset_uses_only_its_members(self):
        rows = layer.between_tools(self.systems(), ["P0", "P1", "P2", "P3"], "synthetic")
        self.assertTrue(all(row["n"] == 4 for row in rows))

    def test_a_patient_with_two_publications_stops(self):
        systems = self.systems()
        systems[main.SYSTEMS[3]] = pairs(lambda index: 0.0, lambda index: 1.0, publication=lambda index: "PMID:9")
        with self.assertRaises(ValueError):
            layer.between_tools(systems, ["P%d" % index for index in range(6)], "synthetic")


class Complement(unittest.TestCase):
    def test_the_two_groups_are_exact_complements(self):
        labels = ["all_exclusive", "some_exclusive", "no_exclusive_support", "no_association_final", "some_exclusive", "no_exclusive_support"]
        cases = pd.DataFrame([dict(patient_id="P%d" % index, publication="PMID:%d" % (index % 3 + 1), final_class=label,
                                   baseline_top1=0.0, final_top1=1.0 if label != "no_association_final" else 0.0)
                              for index, label in enumerate(labels)])
        rows = {row["category"]: row for row in layer.complement(cases, "synthetic")}
        self.assertEqual(set(rows), {"exclusive_own_publication_support", "no_exclusively_own_publication_supported_association_identified"})
        self.assertEqual(rows["exclusive_own_publication_support"]["patients"], 3)
        self.assertEqual(rows["no_exclusively_own_publication_supported_association_identified"]["patients"], 3)
        self.assertEqual(sum(row["patients"] for row in rows.values()), len(cases))
        self.assertAlmostEqual(rows["exclusive_own_publication_support"]["final_pct"], 100.0)
        self.assertAlmostEqual(rows["no_exclusively_own_publication_supported_association_identified"]["final_pct"], 200.0 / 3)


class February(unittest.TestCase):
    def frame(self, endpoints):
        return pd.DataFrame([dict(system="synthetic", previous=previous, endpoint=endpoint, cases=10, gained=gained, lost=lost,
                                  contribution_pp=1.0, net_credit_change=1.0, candidate_entries=0)
                             for previous, endpoint, gained, lost in endpoints])

    def test_the_february_step_and_the_first_changing_step_after_it(self):
        chosen = layer.february(self.frame([("2025-11-25", "2026-01-08", 3, 1), ("2026-01-08", "2026-02-16", 5, 2),
                                            ("2026-02-16", "2026-02-28", 0, 0), ("2026-02-28", "2026-05-13", 4, 0)]))
        self.assertEqual([(row["step"], row["endpoint"]) for row in chosen],
                         [("into_february_2026", "2026-02-16"), ("first_changing_step_after", "2026-05-13")])

    def test_the_february_step_may_be_the_last(self):
        chosen = layer.february(self.frame([("2025-11-25", "2026-01-08", 3, 1), ("2026-01-08", "2026-02-16", 5, 2)]))
        self.assertEqual([row["step"] for row in chosen], ["into_february_2026"])

    def test_no_february_step_stops(self):
        with self.assertRaises(ValueError):
            layer.february(self.frame([("2025-11-25", "2026-01-08", 3, 1)]))


if __name__ == "__main__":
    unittest.main()
