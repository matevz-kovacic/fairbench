"""Build complete historical HPO states using their actual asset availability."""

from datetime import date


REQUIRED = ("hp.obo", "genes_to_phenotype.txt")


def build(releases, study_date, unsupported):
    intervals, omitted = [], []
    seen = set()

    for release in releases:
        if release["draft"] or release["prerelease"] or not release.get("published_at"):
            continue

        published = release["published_at"][:10]

        if published > study_date.isoformat():
            continue

        if release["tag_name"] in unsupported:
            omitted.append({"release": release["tag_name"], "reason": unsupported[release["tag_name"]]})
            continue

        assets = {item["name"]: item for item in release["assets"]}

        if not all(name in assets for name in REQUIRED):
            omitted.append({"release": release["tag_name"], "reason": "incomplete_historical_resources"})
            continue

        resources = {}
        dates = [published]

        for name in REQUIRED:
            asset = assets[name]
            dates.extend((asset["created_at"][:10], asset["updated_at"][:10]))
            digest = asset.get("digest") or ""
            resources[name] = {"name": name, "url": asset["browser_download_url"], "bytes": asset["size"],
                               "sha256": digest[7:] if digest.startswith("sha256:") else None}

        available = max(dates)
        date.fromisoformat(available)

        if available > study_date.isoformat():
            omitted.append({"release": release["tag_name"], "reason": "assets_changed_after_study_date"})
            continue

        if available in seen:
            raise ValueError("Ambiguous HPO states published on the same day: " + available)

        seen.add(available)
        intervals.append({"id": "hpo_" + available, "assembly": "hg38", "start_inclusive": available,
                          "release": release["tag_name"], "evidence": release["html_url"], "resources": resources})

    return sorted(intervals, key=lambda row: row["start_inclusive"]), omitted
