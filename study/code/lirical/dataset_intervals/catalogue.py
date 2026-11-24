"""Pure construction of complete, dated component states; no inferred release dates."""

from datetime import date


REQUIRED = ("hp.json", "phenotype.hpoa", "genes_to_disease.txt")


def hpo_releases(releases, study_date):
    result, omitted = [], []

    for release in releases:
        if release["draft"] or release["prerelease"] or not release.get("published_at"):
            continue

        published = release["published_at"][:10]

        if published > study_date.isoformat():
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
                               "sha256": digest.removeprefix("sha256:") if digest.startswith("sha256:") else None}

        available = max(dates)

        if available > study_date.isoformat():
            omitted.append({"release": release["tag_name"], "reason": "assets_changed_after_study_date"})
            continue

        result.append({"id": release["tag_name"], "available_at": available,
                       "evidence": release["html_url"], "resources": resources})

    return result, omitted


def build(hpo, genomes, study_date):
    hpo = sorted(hpo, key=lambda row: (row["available_at"], row["id"]))
    result = []

    for assembly in sorted({row["assembly"] for row in genomes}):
        variants = sorted((row for row in genomes if row["assembly"] == assembly), key=lambda row: row["available_at"])
        events = sorted({row["available_at"] for row in [*hpo, *variants] if row["available_at"] <= study_date.isoformat()})

        for event in events:
            date.fromisoformat(event)
            known_hpo = [row for row in hpo if row["available_at"] <= event]
            known_genomes = [row for row in variants if row["available_at"] <= event]

            if not known_hpo or not known_genomes:
                continue

            annotation, genome = known_hpo[-1], known_genomes[-1]
            result.append({"id": assembly + "_" + event, "assembly": assembly, "start_inclusive": event,
                           "hpo": annotation, "genome": genome})

    return sorted(result, key=lambda row: (row["start_inclusive"], row["assembly"]))
