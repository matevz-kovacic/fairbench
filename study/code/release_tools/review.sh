#!/usr/bin/env bash
# The host needs Docker/Compose and Bash, not a scientific Python environment.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$project_root"
compose=(docker compose -f compose.yaml)
action="${1:-plan}"
case "$action" in
  build) "${compose[@]}" build ;;
  plan|check|freeze) "${compose[@]}" run --rm --no-deps reviewer "$action" ;;
  claims) "${compose[@]}" run --rm --no-deps reviewer claims "${@:2}" ;;
  dates) "${compose[@]}" run --rm --no-deps date-evidence ;;
  proof-profiles)
    "${compose[@]}" run --rm --no-deps proof-acquire
    "${compose[@]}" run --rm --no-deps --entrypoint python source-proof -B /opt/audit/proof_profiles.py ;;
  verify-proofs)
    "${compose[@]}" run --rm --no-deps --entrypoint python source-proof -B /opt/audit/proof_verify.py ;;
  components)
    case "${2:-}" in
      exomiser|lirical) "${compose[@]}" run --rm --no-deps "components-$2" "${@:3}" ;;
      *) echo 'components requires a supported system name' >&2; exit 2 ;;
    esac ;;
  trace)
    case "${2:-}" in
      exomiser)
        "${compose[@]}" run --rm --no-deps source-trace-exomiser --snapshot hg38_2026-05-13 \
          --patient PMID_38977784_F01_II_1 --patient PMID_39003500_Family_1_individual_1 \
          --patient PMID_29290338_Family_BRA_R38_individual_RS ;;
      lirical)
        "${compose[@]}" run --rm --no-deps source-trace-lirical --snapshot hg38_2026-09-03 \
          --patient PMID_39003500_Family_1_individual_1 --patient PMID_38977784_F01_II_1 \
          --patient PMID_38991538_Individual_10_PMGRC_388_388_0 ;;
      *) echo 'trace requires exomiser or lirical' >&2; exit 2 ;;
    esac ;;
  analyze-main|verify-main)
    # Reads only the new native SQLite directories; no old author bundle is mounted.
    extra=()
    if [[ "$action" == verify-main ]]; then extra+=(--verify); fi
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_analysis.py \
      --native-root /repository/results/native/main --output /output/main "${extra[@]}" ;;
  analyze-supplement|verify-supplement)
    extra=()
    if [[ "$action" == verify-supplement ]]; then extra+=(--verify); fi
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_supplement.py "${extra[@]}" ;;
  analyze-reassessments|verify-reassessments)
    extra=()
    if [[ "$action" == verify-reassessments ]]; then extra+=(--verify); fi
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_reassessments.py "${extra[@]}" ;;
  analyze-established|verify-established)
    extra=()
    if [[ "$action" == verify-established ]]; then extra+=(--verify); fi
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_established.py "${extra[@]}" ;;
  analyze-review|verify-review)
    extra=()
    if [[ "$action" == verify-review ]]; then extra+=(--verify); fi
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_review.py "${extra[@]}" ;;
  render-paper|verify-displays)
    extra=()
    if [[ "$action" == verify-displays ]]; then extra+=(--verify); fi
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_displays.py "${extra[@]}" ;;
  verify-conversions)
    "${compose[@]}" run --rm --no-deps --entrypoint python analysis -B /opt/analysis/fresh_conversions.py ;;
  download)
    "${compose[@]}" run --rm --no-deps reviewer preflight prepare
    "${compose[@]}" run --rm --no-deps prepare ;;
  run)
    case "${2:-}" in
      exomiser|lirical|phrank|phen2disease|reassessment-exomiser|reassessment-lirical|reassessment-phen2disease|reassessment-phen2gene) ;;
      *) echo 'run requires a documented system name' >&2; exit 2 ;;
    esac
    "${compose[@]}" run --rm --no-deps reviewer freeze
    "${compose[@]}" run --rm --no-deps "$2" ;;
  all)
    "${compose[@]}" build
    "${compose[@]}" run --rm --no-deps reviewer preflight all
    bash "${BASH_SOURCE[0]}" check
    bash "${BASH_SOURCE[0]}" freeze
    bash "${BASH_SOURCE[0]}" dates
    bash "${BASH_SOURCE[0]}" download
    # One native system owns the machine at a time. Its internal workers and
    # bounded downloads provide concurrency without overlapping giant stores.
    for system in exomiser lirical phrank phen2disease; do
      bash "${BASH_SOURCE[0]}" run "$system"
    done
    for system in exomiser lirical phen2disease phen2gene; do
      bash "${BASH_SOURCE[0]}" run "reassessment-$system"
    done
    bash "${BASH_SOURCE[0]}" proof
    bash "${BASH_SOURCE[0]}" analyze
    bash "${BASH_SOURCE[0]}" verify ;;
  analyze)
    for stage in analyze-main analyze-supplement analyze-established analyze-reassessments analyze-review render-paper; do
      bash "${BASH_SOURCE[0]}" "$stage"
    done ;;
  proof)
    bash "${BASH_SOURCE[0]}" proof-profiles
    for system in exomiser lirical; do
      bash "${BASH_SOURCE[0]}" components "$system"
      bash "${BASH_SOURCE[0]}" trace "$system"
    done
    bash "${BASH_SOURCE[0]}" verify-proofs ;;
  verify)
    if [[ "${2:-}" == conversions ]]; then
      bash "${BASH_SOURCE[0]}" verify-conversions
    else
      for stage in check verify-main verify-supplement verify-established verify-reassessments verify-conversions verify-proofs verify-review verify-displays; do
        bash "${BASH_SOURCE[0]}" "$stage"
      done
      "${compose[@]}" run --rm --no-deps reviewer claims
    fi ;;
  *) echo 'Usage: bash code/release_tools/review.sh {build|plan|check|claims [--inventory]|dates|download|run SYSTEM|all|analyze|proof|verify [conversions]|render-paper}' >&2; exit 2 ;;
esac
