"""
Unit: exomiser.dataset_intervals.test_intervals
Layer: Tests
Purpose: Verify automatic date estimation and the resulting dataset timelines.
Contract: Test pure public APIs using valid component records. Cover calibration,
          availability constraints, monotonic version dates, explicit estimates,
          component carry-forward, same-day updates and the inclusive study date.
          Do not consult network, filesystem timestamps or the current clock.
"""

import unittest
from datetime import date

from . import dating, intervals


def resource(tag, component, available_by, basis="archived_listing"):
    announcement = ""

    if basis in ("data_announcement", "release_announcement_assumed"):
        announcement = available_by

    return {
        "release": tag,
        "component": component,
        "announcement_date": announcement,
        "available_by": available_by,
        "date_basis": basis,
        "download_urls": f"https://example.org/{tag}_{component}.zip",
        "checksum_urls": "",
        "sha256": "",
        "evidence_urls": "https://example.org/evidence",
        "evidence_files": "evidence/source.snapshot",
        "notes": "",
    }


def dated_resource(tag, component, boundary):
    row = resource(tag, component, boundary, "data_announcement")

    return dating.assign_dates([row], date(2026, 10, 23))[0]


class DateEstimationTests(unittest.TestCase):
    def test_documented_component_after_horizon_is_explicitly_excluded(self):
        rows = [dated_resource("1711", name, "2017-12-12") for name in ("hg19", "hg38", "phenotype")]
        future = dated_resource("2609", "phenotype", "2026-10-23")
        future["available_by"] = "2027-01-01"
        plan = intervals.documented_plan([*rows, future], date(2026, 10, 23))
        self.assertEqual(plan["excluded_resources"][0]["reason"], "component_availability_after_study_date")

    def test_processing_inputs_attach_the_plans_independent_component_sources(self):
        rows = [
            dated_resource("2309", "hg19", "2023-10-26"),
            dated_resource("2309", "hg38", "2023-10-26"),
            dated_resource("2309", "phenotype", "2023-10-26"),
            dated_resource("2402", "phenotype", "2024-02-29"),
        ]
        plan = intervals.build_plan(rows, date(2024, 3, 1))
        prepared = intervals.processing_inputs(plan)

        self.assertEqual([row["id"] for row in prepared], [row["id"] for row in plan["intervals"]])
        later = next(row for row in prepared if row["id"] == "hg38_2024-02-29")
        self.assertIs(later["genome"], plan["resources"]["hg38:2309"])
        self.assertIs(later["phenotype"], plan["resources"]["phenotype:2402"])
        self.assertNotIn("genome", plan["intervals"][0])

    def test_future_release_month_is_not_pulled_back_into_study(self):
        row = resource("2602", "hg38", "")

        self.assertEqual(dating.assign_dates([row], date(2025, 12, 31)), [])

    def test_median_calibration_handles_delayed_release_outlier(self):
        rows = [
            resource("1711", "hg38", "2017-12-12", "software_release"),
            resource("1802", "hg38", "2018-03-07", "software_release"),
            resource("1805", "hg38", "2018-11-11", "public_usage_report"),
            resource("1902", "hg38", "2019-09-17", "release_announcement_assumed"),
            resource("2109", "hg38", "2021-09-23", "software_release"),
        ]

        dated = dating.assign_dates(rows, date(2026, 10, 23))
        estimate = next(row for row in dated if row["release"] == "1805")

        self.assertEqual(estimate["publication_date"], "2018-06-08")
        self.assertEqual(estimate["publication_details"]["lag_days"], 38)
        self.assertEqual(len(estimate["publication_details"]["calibration"]), 4)
        self.assertTrue(estimate["publication_is_estimate"])
        self.assertEqual(estimate["publication_confidence"], "low")

    def test_available_by_caps_estimate_without_becoming_default_release_date(self):
        rows = [
            resource("2007", "phenotype", "2020-08-01", "data_announcement"),
            resource("2102", "phenotype", "2021-02-10"),
            resource("2109", "phenotype", "2021-09-23", "data_announcement"),
        ]

        dated = dating.assign_dates(rows, date(2026, 10, 23))
        estimate = dated[1]

        self.assertEqual(estimate["publication_date"], "2021-02-10")
        self.assertTrue(estimate["publication_details"]["adjusted_for_constraints"])

    def test_no_anchor_uses_nominal_month_end_and_marks_estimate(self):
        row = resource("1909", "hg38", "2022-06-16")
        estimated = dating.assign_dates([row], date(2026, 10, 23))[0]

        self.assertEqual(estimated["publication_date"], "2019-09-30")
        self.assertEqual(estimated["publication_method"], "release_month_end_estimate")
        self.assertTrue(estimated["publication_is_estimate"])

    def test_constraints_allow_equal_dates_without_inventing_extra_day(self):
        rows = [
            resource("1802", "phenotype", "2018-08-01", "data_announcement"),
            resource("1805", "phenotype", "2018-11-07"),
            resource("1807", "phenotype", "2018-08-01", "data_announcement"),
        ]

        dated = dating.assign_dates(rows, date(2026, 10, 23))

        self.assertEqual([row["publication_date"] for row in dated], ["2018-08-01"] * 3)
        self.assertTrue(dated[1]["publication_details"]["adjusted_for_constraints"])

    def test_contradictory_documented_dates_are_not_silently_rewritten(self):
        rows = [
            resource("1802", "hg38", "2018-08-01", "data_announcement"),
            resource("1805", "hg38", "2018-07-01", "data_announcement"),
        ]

        with self.assertRaises(ValueError) as caught:
            dating.assign_dates(rows, date(2026, 10, 23))

        self.assertEqual(caught.exception.args[0]["code"], "publication_date_conflict")


class IntervalPlanTests(unittest.TestCase):
    def test_documented_plan_never_uses_an_interpolated_early_date(self):
        rows = [dated_resource("1711", component, "2017-12-12") for component in ("hg19", "hg38", "phenotype")]
        row = dated_resource("1805", "hg38", "2018-06-08")
        row.update(available_by="2018-11-11", date_basis="public_usage_report", publication_is_estimate=True)
        plan = intervals.documented_plan([*rows, row], date(2018, 12, 31))
        state = next(value for value in plan["intervals"] if value["genome_resource"] == "hg38:1805")
        self.assertEqual(state["start_inclusive"], "2018-11-11")
        self.assertEqual(plan["resources"]["hg38:1805"]["estimated_publication_date"], "2018-06-08")

    def test_undocumented_components_are_retained_as_explicit_exclusions(self):
        rows = [dated_resource("1711", component, "2017-12-12") for component in ("hg19", "hg38", "phenotype")]
        assumed = dated_resource("1902", "hg38", "2019-09-17")
        assumed["date_basis"] = "release_announcement_assumed"
        plan = intervals.documented_plan([*rows, assumed], date(2020, 1, 1))
        self.assertNotIn("hg38:1902", plan["resources"])
        self.assertEqual(plan["excluded_resources"][0]["reason"], "component_availability_not_documented")

    def test_late_evidence_for_an_old_version_cannot_roll_the_state_back(self):
        rows = [dated_resource("1711", component, "2017-12-12") for component in ("hg19", "hg38", "phenotype")]
        rows.extend([dated_resource("1802", "hg38", "2019-01-01"), dated_resource("1805", "hg38", "2018-06-01")])
        plan = intervals.documented_plan(rows, date(2020, 1, 1))
        timeline = [row for row in plan["intervals"] if row["assembly"] == "hg38"]
        self.assertEqual([row["genome_resource"] for row in timeline], ["hg38:1711", "hg38:1805"])
        self.assertIn("hg38:1802", plan["resources_without_patient_interval"])

    def test_component_carry_forward_and_study_date_inclusion(self):
        rows = []

        for component in ("hg19", "hg38", "phenotype"):
            rows.append(dated_resource("1711", component, "2017-12-12"))
            rows.append(dated_resource("1802", component, "2018-03-07"))

        rows.extend([
            dated_resource("1805", "hg19", "2018-06-08"),
            dated_resource("1805", "hg38", "2018-06-08"),
            dated_resource("1807", "phenotype", "2018-08-08"),
        ])

        plan = intervals.build_plan(rows, date(2018, 12, 31))
        timeline = [row for row in plan["intervals"] if row["assembly"] == "hg38"]

        self.assertEqual(len(timeline), 4)
        self.assertEqual(timeline[2]["genome_resource"], "hg38:1805")
        self.assertEqual(timeline[2]["phenotype_resource"], "phenotype:1802")
        self.assertEqual(timeline[3]["phenotype_resource"], "phenotype:1807")
        self.assertEqual(timeline[-1]["end_exclusive"], "2019-01-01")
        self.assertEqual(plan, intervals.build_plan(list(reversed(rows)), date(2018, 12, 31)))

    def test_same_day_superseded_resources_remain_in_plan(self):
        rows = [dated_resource("1711", component, "2017-12-12") for component in ("hg19", "hg38", "phenotype")]
        rows.append(dated_resource("1802", "hg38", "2018-06-08"))
        rows.append(dated_resource("1805", "hg38", "2018-06-08"))
        plan = intervals.build_plan(rows, date(2018, 12, 31))

        self.assertIn("hg38:1802", plan["resources"])
        self.assertIn("hg38:1802", plan["resources_without_patient_interval"])
        self.assertTrue(all(row["start_inclusive"] < row["end_exclusive"] for row in plan["intervals"]))

    def test_incomplete_assembly_plan_fails(self):
        rows = [dated_resource("1711", "phenotype", "2017-12-12")]

        with self.assertRaises(ValueError) as caught:
            intervals.build_plan(rows, date(2018, 12, 31))

        self.assertEqual(caught.exception.args[0]["code"], "dataset_intervals_invalid")


if __name__ == "__main__":
    unittest.main()
