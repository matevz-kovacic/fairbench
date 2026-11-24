"""
Unit: original_benchmarks.phen2gene.reporting.manuscript
Layer: Core
Purpose: Generate editable manuscript text and clearly labelled table captions.
Contract: Describe the measured subset and three arms without extrapolating to
          unobserved patients or claiming an exact correction of the whole paper.
"""

from .statistics import BOOTSTRAP_DRAWS, BOOTSTRAP_SEED


LABELS = {"knowledge_timing": "Rebuilt reference versus historical",
          "released_vs_historical": "Released reference versus historical",
          "reconstruction_control": "Released versus rebuilt reference"}


def create(summary, tables, invocation):
    # Phase 1: State the run scope before presenting any effect estimate.
    scope = _scope(summary)
    results = _results(summary, tables)

    # Phase 2: Record the actual calculation and its interpretation limits.
    methods = _methods(invocation)
    limitations = list(summary["limitations"]) + [
        "Discovery strata are unresolved for " + str(tables["unresolved_strata"]) + " paired patients. Zero classified cases in a stratum is not evidence that the cohort contains no such cases.",
        "Bootstrap intervals describe sampling variation conditional on these publicly recoverable patients and fixed inputs. They do not quantify dating errors, missing historical data or selection bias.",
        "Source PMID clustering does not establish independence across publications, genes or families. Intervals are exploratory and unadjusted for multiple endpoints or subgroups; no significance claims are generated.",
    ]

    # Phase 3: Supply captions that remain attached to exported manuscript tables.
    captions = [
        "Table 1. Paired Top 1, Top 3 and Top 10 retrieval accuracy on the temporally eligible subset. Values are successes/N (%). Difference is reference minus comparator, in percentage points; positive values indicate higher reference accuracy. CI is a 95% publication-cluster bootstrap interval. NA denotes an unavailable or uninformative interval, not zero uncertainty.",
        "Supplementary Table 1. All endpoints (Top 1/3/10/50/100/250), source groups and discovery strata. The reconstruction control uses released minus rebuilt reference; the knowledge-timing comparison uses rebuilt reference minus historical. Empty strata have N=0 and no estimate.",
        "Supplementary Table 2. Cohort accounting and mutually exclusive primary exclusion reasons. Date eligibility is fixed before scoring; released-replay mismatches are excluded before rebuilt or historical scoring. Flow stages are nested, not additive. Source dates, rather than an exhaustive first-appearance audit, define the default cutoff.",
        "Supplementary Table 3. Patient-level dates, eligibility, selected historical states, ranks, tie bounds and candidate counts. Absent causal genes remain failures. Source input checksums connect each row to the frozen original cohort.",
        "Supplementary Table 4. Accuracy on inputs whose released scores and entire ranking were reproduced, including cases excluded from temporal comparison for other reasons. Replay mismatches are counted separately and remain in the patient-level evidence. These denominators differ from the eligible paired analysis.",
        "Supplementary Table 5. Historical states actually used, patient counts, component dates and SHA-256 identities. Complete provenance is retained in datasets.json, states/ and invocation.json.",
    ]

    return {"scope": scope, "results": results, "methods": methods, "limitations": limitations, "captions": captions}


def _scope(summary):
    if summary["status"] == "software_validation":
        return "SOFTWARE VALIDATION ONLY. These selected test patients are not a cohort effect estimate and must not be used as research results."

    if summary["selected_cases"] != summary["source_cohort_cases"]:
        return "SELECTED-SUBSET RUN. Results describe only the explicitly selected cases, not the complete released cohort."

    return "COMPLETE RELEASED-INPUT RUN. Historical comparisons describe only the eligible paired subset."


def _results(summary, tables):
    paragraphs = [
        "Of " + str(summary["source_cohort_cases"]) + " released patient input files, this run selected "
        + str(summary["selected_cases"]) + ". The released whole-gene ranking was reproduced for "
        + str(summary["replay_checks_passed"]) + " selected inputs. " + str(summary["paired_cases"])
        + " patients passed replay verification and the predeclared date, phenotype-input and recoverable-snapshot rules and were measured in all three arms.",
    ]

    if summary["exclusions"]:
        counts = [key + " (n=" + str(value) + ")" for key, value in sorted(summary["exclusions"].items())]
        paragraphs.append("Temporal-comparison exclusions were: " + "; ".join(counts) + ".")

    for name in LABELS:
        rows = [row for row in tables["primary"] if row["comparison"] == name]

        if not rows or not rows[0]["n"]:
            continue

        values = ["Top " + str(row["top_k"]) + ": " + accuracy(row, "reference") + " versus " + accuracy(row, "comparator")
                  + "; difference " + number(row["difference_pp"], signed=True) + " pp (95% CI " + interval(row) + ")"
                  for row in rows]
        paragraphs.append(LABELS[name] + " among the same " + str(rows[0]["n"]) + " patients from "
                          + str(rows[0]["publication_clusters"]) + " source publications: " + "; ".join(values) + ".")

    paragraphs.append("These estimates measure performance changes in a public, reconstructable subset under fixed software and changed knowledge inputs. They do not estimate the corrected accuracy of the entire published benchmark or identify which individual publications caused the changes.")

    return paragraphs


def _methods(invocation):
    engine = invocation["catalogue"]["engine"]

    return [
        "Every paired comparison uses the same patients, the same Top-k threshold and the authors' same rounded-median candidate-background ranking rule in both conditions. A different fractional-tie convention is not substituted for this endpoint.",
        "Original Phen2Gene release " + engine["release"] + " inputs were acquired automatically from pinned public artifacts. The author scorer (commit "
        + engine["scoring_commit"] + ") and native knowledge generator (commit " + engine["generator_commit"]
        + ") were held fixed. Original HPO inputs, literal causal-gene labels and ten released 999-gene backgrounds were preserved. Downloads were checksum-verified before atomic publication.",
        "Dating reused the main experiment's PubMed summary/full-record resolver and publisher metadata checks. The earliest source-paper print/electronic publication date was used, with documented earlier-case corrections. Uncertain dates were accepted only when their entire range selected the same strictly earlier complete historical state. Missing dates and known unresolved earlier-case identities were excluded before scoring. The state was the latest recovered complete state, not necessarily all knowledge available at the time.",
        "Three arms were scored: released knowledge and weights; knowledge and weights regenerated from reference databases; and knowledge and weights regenerated from complete prepublication databases. The principal knowledge-timing comparison was rebuilt reference minus historical. Released minus historical was also reported, with released minus rebuilt reference measuring reconstruction discrepancies. Every released whole-gene ranking was checked against the authors' output before reporting.",
        "The endpoint followed the author's rounded median rank across ten candidate backgrounds plus the causal gene. Top 1, 3 and 10 were reported as main endpoints; Top 50, 100 and 250 were also tabulated. A missing causal gene was an unsuccessful retrieval, not an exclusion. Each patient contributed once, with the same denominator in paired arms. Whole-gene ranks, candidate counts and tie bounds were retained separately.",
        "The paired difference was 100 times (reference successes minus comparator successes)/N. Exploratory 95% percentile intervals used "
        + str(BOOTSTRAP_DRAWS) + " bootstrap replicates, sampling source PMIDs with replacement and retaining all their patients and paired arm results together. Patient-weighted proportions were recomputed for each replicate. NumPy PCG64 used base seed "
        + str(BOOTSTRAP_SEED) + " plus a SHA-256-derived subset seed; percentile interpolation was linear. Candidate backgrounds were not resampled as independent patients. Intervals were suppressed for software tests, fewer than two publications, missing cluster identifiers or degenerate bootstrap distributions. Fewer than ten publications were flagged; this is a reporting caution, not a validated sufficiency threshold.",
        "Bootstrap rationale: https://www.bmj.com/content/350/bmj.h2622 ; numerical implementation: https://numpy.org/doc/1.26/reference/random/generated/numpy.random.Generator.multinomial.html . No inferential claim is made about inaccessible or undated cases. Study cutoff: " + invocation["study_date"] + ".",
    ]


def number(value, *, signed=False):
    if value is None:
        return "NA"

    return format(value, "+.1f" if signed else ".1f")


def accuracy(row, arm):
    return str(row[arm + "_successes"]) + "/" + str(row["n"]) + " (" + number(row[arm + "_percent"]) + "%)"


def interval(row):
    if row["difference_ci_low_pp"] is None:
        return "NA: " + row["ci_status"]

    suffix = "; few publications" if row["ci_status"] == "few_publications" else ""

    return number(row["difference_ci_low_pp"]) + " to " + number(row["difference_ci_high_pp"]) + suffix
