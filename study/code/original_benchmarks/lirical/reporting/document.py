"""
Unit: original_benchmarks.lirical.reporting.document
Layer: Core
Purpose: Generate manuscript prose and limitations from actual paired outcomes.
Contract: Disease endpoint only; never imply that a 2022 reference corrects the
          original paper's genotype-plus-phenotype performance.
"""


def create(summary, calculated, plan):
    validation = summary["status"] == "software_validation"
    scope = ("SOFTWARE VALIDATION ONLY: selected test cases are not cohort research estimates." if validation else
             "LIRICAL original public phenotype-only cohort: recovered 2022 reference versus complete recovered historical inputs.")

    if summary["selected_entries"] != summary["original_entries"]:
        scope += " This run selected only part of the original cohort."

    results = ["The original public release contains " + str(summary["original_entries"]) + " phenopackets. This run measured "
               + str(summary["selected_entries"]) + " selected entries; " + str(summary["paired_entries"])
               + " were eligible for paired historical comparison across " + str(summary["historical_states"]) + " recovered states."]

    for row in calculated["primary"]:
        if not row["n"]:
            continue

        results.append("Top " + str(row["top_k"]) + " disease retrieval: reference " + number(row["reference_percent"])
                       + "% versus historical " + number(row["historical_percent"]) + "% among the same " + str(row["n"])
                       + " entries; difference " + number(row["difference_pp"], signed=True) + " percentage points (95% CI "
                       + interval(row) + "; " + str(row["publication_clusters"]) + " source-publication clusters).")

    methods = [
        "Both conditions use the same patients, ranked target, Top-k threshold and original LIRICAL ranking rule. The primary calculation uses the native consecutive disease ranks, including native tie order, assigned by CaseEvaluator.evaluateRanks and used by PhenoOnlyCaseSimulator.run in release 1.0.0. The scoring-policy.json file records the source commit. Fractional credit and alternative tie policies are sensitivity analyses.",
        "The coordinator independently downloaded the 384 original phenopackets from Zenodo record 3905420 and LIRICAL v1.0.0. Checksums, source patient bytes, acquisition receipts and implementation provenance were frozen. Prepared patient inputs from the main experiment were not used. Positive and negated phenotypes and literal OMIM disease outcomes were preserved.",
        "Source-publication dates used the main experiment's PubMed ESummary, full-record EFetch and publisher-date resolver code, with study-owned evidence. Unresolved metadata, missing dates, unresolved earlier-case identities, contradictory original phenotypes, and unavailable complete prior states were excluded before scoring. A partial publication date was eligible only if both bounds selected the same state, with both components strictly before the earliest bound. Equal-day resources were excluded.",
        "The original executable's ontology loader, disease parser, likelihood-ratio model and phenotype-only CaseEvaluator generated all scores. A thin invocation bridge did not replace scoring equations. Disease candidates were the native OMIM and DECIPHER profiles. The causal gene is descriptive metadata, not a scoring input or retrieval endpoint. No VCF or genotype resource was used.",
        "The reference used the complete HPO ontology and annotation release dated 2022-10-05. Each historical arm replaced both ontology and complete annotations with the latest recovered components strictly before the case date. Candidate profiles and phenotype frequencies were reconstructed by the original parser. Unavailable query phenotypes were recorded and omitted, preserving their original signs; absent correct diseases remained retrieval failures. Empty queries retained the native uniform-prior ranking and explicit tie bounds.",
        "Legacy twelve- and fourteen-column files were explicitly projected into the original parser's twelve-column schema. The oldest layout has no onset or frequency fields; the native default applies. The older MIM namespace was normalized to OMIM. Legacy aspect and synonym columns were not interpreted as modifiers. Legacy Latin-1 text fallback and nonsemantic ontology syntax repairs are recorded. State-local aliases and unambiguous obsolete replacements were resolved; unresolvable annotation terms were counted and omitted. Legacy named frequencies used documented historical percentages (very rare 1%, rare 5%, occasional 7.5%, frequent 33%, typical/variable 50%, common 75%, hallmark 90%, obligate 100%); numeric ranges used midpoints. Unrecognized frequencies used the native default and were counted. These historical conversions are reconstruction assumptions. Original HPO frequency-category IDs retained native semantics. Parser errors abort the run. Opt-in deep inspection independently compares all parsed edges, profile categories and frequencies to normalized source rows.",
        "Primary Top 1, 3 and 10 accuracy uses the saved original evaluator ranks. Fractional credit over tied positions, deterministic lexical ranks and best/worst tie bounds are reported separately as sensitivity analyses. Candidate counts are retained. Paired differences are reference minus historical accuracy on identical eligible entries. Missing targets contribute zero success. Additional Top 5, 20, 50 and 100 cutoffs are exploratory.",
        "Exploratory 95% percentile intervals use 10,000 whole-source-publication bootstrap replicates with patient pairing preserved. PCG64 uses seed 20261030 plus a SHA-256-derived subset seed; quantiles use linear interpolation. No intervals are estimated for software tests, fewer than two publication clusters, or degenerate bootstrap distributions. Fewer than ten publications are flagged. These intervals do not cover historical reconstruction uncertainty.",
        "Strata distinguish first-observed disease gene, first-observed association in an already observed gene, established association, and unresolved status. They are explicitly source-cohort proxies, calculated using all dated original inputs before selection or scoring; they are not curated discovery classifications. Sensitivity tables restrict the oldest recovered component to at most 90, 180 or 365 days of age. Uncertain monthly build ages are conservatively measured from the month's start.",
    ]
    limitations = [
        "The paper used HPO 2019-09-06 and an annotation file downloaded 2019-10-16. The exact latter artifact and original per-case outcomes were not recovered. The 2022 comparison is not an exact replay or correction of published accuracy. The paper's genotype-plus-phenotype headline and controlled-access cohort are outside this phenotype-only reconstruction.",
        "An earlier recovered archive may omit knowledge already available before the patient's publication. The entire paired difference therefore cannot automatically be called postpublication contamination, its lower bound, or the inflation of the original paper's accuracy.",
        "Dates identify the cited case source, not a guaranteed exhaustive first appearance of each individual. Discovery strata are proxies within a finite public cohort. Related individuals and genes can create dependence beyond source publications. Published phenotype descriptions may contain information unavailable before diagnosis.",
        "Annotation-format repairs, frequency conversions, term losses, reference timing and archive age are reported with each state. The eligible subset is selected by evidence availability and is not assumed representative of the full original cohort or current clinical practice.",
    ]
    captions = [
        "Table 1. Paired Top 1, 3 and 10 disease retrieval in the original public LIRICAL cohort, using original native disease ranks in both conditions. Positive percentage-point differences indicate higher recovered-reference accuracy. Uncertainty resamples whole source publications. NA denotes unavailable uncertainty, not zero uncertainty.",
        "Supplementary tables. Full eligibility flow; all selected patient ranks, original targets, dates and candidate counts; discovery-proxy strata; tie and archive-age sensitivities; complete component provenance. The reference is the recovered 2022 state, not the original paper baseline.",
    ]

    return {"scope": scope, "results": results, "methods": methods, "limitations": limitations, "captions": captions}


def number(value, *, signed=False):
    return "NA" if value is None else format(value, "+.2f" if signed else ".2f")


def interval(row):
    if row["difference_ci_low_pp"] is None:
        return "NA: " + row["ci_status"]

    suffix = "; few publications" if row["ci_status"] == "few_publications" else ""

    return number(row["difference_ci_low_pp"]) + " to " + number(row["difference_ci_high_pp"]) + suffix
