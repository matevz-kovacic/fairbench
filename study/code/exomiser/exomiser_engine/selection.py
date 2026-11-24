"""
Unit: exomiser.exomiser_engine.selection
Layer: Core
Purpose: Select the stable Exomiser release and CLI distribution for a study date.
Contract: Pure functions; no filesystem, network, clock, or adapter imports.
          Receive records already validated by the metadata adapter. Each release
          has version (major, minor, patch) or None, draft and prerelease flags,
          published_at (UTC datetime or None), and an assets list. Each asset has
          name and created_at (UTC datetime), plus its download metadata.
          Include the entire supplied calendar date in UTC. Select the highest
          numeric stable version, independently of upstream ordering. Require its
          CLI asset to have existed by that date; never fall back to an older
          engine because an asset is missing. Return the selected input records
          without modifying them. Raise ValueError({code, message, context}) for
          selection failures. Metadata acquisition and persistence belong outside
          this unit; historical availability of today's bytes is not guaranteed.
"""


def select_release(releases, study_date):
    # Phase 1: Restrict releases to stable versions published by the study date.
    eligible = _eligible_releases(releases, study_date)

    # Phase 2: Select the highest version without relying on API ordering.
    return _highest_release(eligible, study_date)


def select_distribution(release, study_date):
    version_text = ".".join(str(part) for part in release["version"])
    expected_name = f"exomiser-cli-{version_text}-distribution.zip"
    candidates = []

    for asset in release["assets"]:
        if asset["name"] != expected_name:
            continue

        if asset["created_at"].date() > study_date:
            continue

        candidates.append(asset)

    if len(candidates) != 1:
        raise ValueError({
            "code": "engine_distribution_unavailable",
            "message": "Expected exactly one CLI distribution available by the study date.",
            "context": {
                "study_date": study_date.isoformat(),
                "asset_name": expected_name,
                "matches": len(candidates),
            },
        })

    return candidates[0]


def _eligible_releases(releases, study_date):
    eligible = []

    for release in releases:
        if release["draft"] or release["prerelease"]:
            continue

        if release["version"] is None or release["published_at"] is None:
            continue

        if release["published_at"].date() > study_date:
            continue

        eligible.append(release)

    return eligible


def _highest_release(releases, study_date):
    if not releases:
        raise ValueError({
            "code": "engine_release_unavailable",
            "message": "No stable Exomiser release was published by the study date.",
            "context": {"study_date": study_date.isoformat()},
        })

    highest_version = max(release["version"] for release in releases)
    candidates = [release for release in releases if release["version"] == highest_version]

    if len(candidates) != 1:
        raise ValueError({
            "code": "engine_release_ambiguous",
            "message": "Multiple release records identify the highest stable version.",
            "context": {
                "study_date": study_date.isoformat(),
                "version": ".".join(str(part) for part in highest_version),
                "matches": len(candidates),
            },
        })

    return candidates[0]
