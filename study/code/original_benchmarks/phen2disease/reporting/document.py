"""
Unit: original_benchmarks.phen2disease.reporting.document
Layer: Core
Purpose: Generate editable manuscript prose from the actual reconstructed results.
Contract: State reconstruction, tie, cohort and temporal limits alongside estimates.
"""


def create(summary, calculated, plan):
    validation = summary["status"] == "software_validation"
    scope = ("SOFTWARE VALIDATION ONLY: selected test cases are not cohort research estimates." if validation else
             "Original public Phen2Disease cohorts: reconstructed reference versus complete recovered historical inputs.")

    if summary["selected_entries"] != summary["original_entries"]:
        scope += " This run selected only part of the released cohort entries."

    results = ["The six original source cohorts contain " + str(summary["original_entries"]) + " benchmark entries, which are not proven unique people. This run measured "
               + str(summary["selected_entries"]) + " selected entries with the released disease profiles and gene links and a recomputed similarity matrix; " + str(summary["paired_entries"])
               + " entries were eligible for paired historical comparison across " + str(summary["historical_states"]) + " recovered states."]

    for row in calculated["primary"]:
        if not row["n"]:
            continue

        results.append(row["cohort"] + ", Top " + str(row["top_k"]) + ": reconstructed-reference accuracy " + number(row["reference_percent"])
                       + "% versus historical accuracy " + number(row["historical_percent"]) + "% among the same " + str(row["n"])
                       + " entries; difference " + number(row["difference_pp"], signed=True) + " percentage points (95% CI " + interval(row)
                       + "; " + str(row["publication_clusters"]) + " source-publication clusters). Ties contribute fractional expected successes.")

    methods = [
        "Both conditions use the same patients, ranked target, Top-k threshold and tie policy. Fractional tie credit is an explicit analysis convention, not a verified reproduction of the original authors' tie handling. The scoring-policy.json file records this distinction.",
        "The coordinator acquired six original publicly released phenotype/gene cohorts, preserving original rows, literal gene labels, positive phenotype inputs and case references. Negated phenotypes were retained as evidence but not supplied as positive inputs. Duplicate source identifiers were retained as distinct rows and excluded from paired analysis when identity was conflicting. No prepared main-experiment patient input was used.",
        "Source-paper dates used the same PubMed ESummary/EFetch and publisher-publication resolver as the main experiment. DOI-only references were matched to exact DOI identities before PubMed acquisition, or dated from publisher metadata. Known earlier-case corrections took precedence. A date range was eligible only when both bounds selected the same complete state, with every component strictly earlier. Book chapters, unresolved metadata, ambiguous earlier identities and cases with no dated prior state were excluded before scoring.",
        "The software was fixed at author commit b9c3b9acfc51226af1290afbeeda17988302574b. Reference disease profiles and gene links were verified exactly against the released disease lists and the 2021 gene/phenotype export. Numeric gene IDs were used for output matching across historical symbol changes; later gene aliases or associations were never inserted into a historical scoring input. Unresolved truth identities were excluded from paired analysis.",
        "Each historical state replaced the entire ontology, disease profiles and disease-to-gene mapping. Information content, Lin similarities, disease scores and maximum-associated-disease gene scores were regenerated. Batched calculations implement the author equations; --deep-inspection compares all gene and disease scores to unchanged author scoring statements. This validation is opt-in and is not repeated during normal measurement runs. Off-diagonal similarities use strict ancestor intersections as in the original code. Zero-information and empty-intersection undefined similarities contribute zero; diagonal similarities remain one.",
        "The original saved similarity matrix and individual complete paper outcomes were not recovered. Consequently the reference arm is a reconstruction, not an exact replay of the published experiment. Gene accuracy is reported at Top 1/3/10 and the paper's additional Top 5/20/50/100 thresholds. Disease results are supplementary and limited to entries with a supplied disease target. Ties use absolute score tolerance 1e-12; primary accuracy averages uniformly over tied positions. Best/worst bounds and deterministic numeric-ID lexical ranks are supplied as sensitivities. Missing targets remain retrieval failures.",
        "Paired differences are reference minus historical accuracy on the same entries. Cohorts are analysed separately because they may overlap. Exploratory 95% percentile intervals use 10,000 whole-publication bootstrap replicates, retaining patient pairs, with PCG64 seed 20261030 plus a SHA-256-derived subset seed and linear quantiles. Cases within a publication are not independent bootstrap units. Software validations, fewer than two clusters, and degenerate intervals are marked unavailable; fewer than ten publications are flagged. There are no adjusted hypothesis tests or population-wide claims.",
        "Discovery strata are explicitly labelled first-observed-in-original-cohorts proxies. They are determined from the full dated input pool before eligibility and scoring: first observed disease gene; first observed gene-disease association in a previously observed gene; previously observed association; unresolved. Gene-only cases cannot establish association novelty. Source author subgroup labels are not silently promoted to curated discovery evidence. Snapshot coverage is recorded separately.",
        "Snapshot-age sensitivity tables restrict the same paired design to cases whose oldest recovered component is at most 90, 180 or 365 days old. Ontology header dates, conservative beginnings of uncertain build months and the other component archive bounds determine age. Empty sensitivity subsets have no estimate.",
    ]
    limitations = [
        "The retested cases are a subset of the original cohorts, not a replacement cohort. The released disease profiles and gene links are verified exactly. The original saved similarity matrix and complete per-case outcomes were not recovered, so equivalence of the regenerated reference has not been established. This is separate from selecting a subset. Original evaluation tie handling also remains unverified. Published aggregate counts are displayed separately, never substituted for a patient-level reference arm.",
        "The most recent recovered archive may be older than knowledge already available before a patient's publication. The whole performance difference therefore cannot automatically be attributed to postpublication contamination, nor treated as a guaranteed lower bound on it.",
        "Publication metadata date the cited source, not an exhaustive audit of each individual's first appearance. Known earlier reports are corrected or excluded. Unidentified cohort overlap, shared genes/families and metadata errors remain outside the bootstrap intervals.",
        "First-observed cohort strata are proxies, not verified biological discoveries. Unresolved categories do not imply zero new diseases. Missing per-case dates, ambiguous literal gene identities and incomplete archives restrict the eligible population.",
        "The clinical presentation is retrospectively extracted from published cases. This experiment does not establish that each recorded phenotype was available to a clinician before diagnosis.",
    ]
    captions = [
        "Table 1. Paired Top 1, 3 and 10 causal-gene retrieval by original cohort. N counts entries, not proven independent people. Values use uniform tie averaging; positive differences indicate higher reconstructed-reference accuracy. Intervals use publication-cluster bootstrap resampling. NA denotes unavailable uncertainty, not zero uncertainty.",
        "Supplementary tables. All original thresholds, disease endpoints where supplied, discovery-proxy strata, snapshot-age and tie sensitivities; complete eligibility flow; patient-level ranks, date evidence and candidate counts; selected historical components and dates. Published aggregate counts are a separate contextual table and are not subtracted from the paired subset.",
    ]

    return {"scope": scope, "results": results, "methods": methods, "limitations": limitations, "captions": captions}


def number(value, *, signed=False):
    return "NA" if value is None else format(value, "+.2f" if signed else ".2f")


def interval(row):
    if row["difference_ci_low_pp"] is None:
        return "NA: " + row["ci_status"]

    suffix = "; few publications" if row["ci_status"] == "few_publications" else ""

    return number(row["difference_ci_low_pp"]) + " to " + number(row["difference_ci_high_pp"]) + suffix
