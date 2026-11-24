"""Native configuration for an explicitly supplied normalized dataset."""

from pathlib import Path


def properties(normalized):
    interval = normalized["interval"]
    assembly = interval["assembly"]
    entries = {
        "exomiser.data-directory": Path(normalized["data_directory"]).resolve().as_posix(),
        "exomiser.phenotype.data-version": interval["phenotype"]["release"],
        "exomiser." + assembly + ".data-version": interval["genome"]["release"],
        "exomiser." + assembly + ".transcript-source": "ensembl",
        "logging.level.com.zaxxer.hikari": "ERROR",
    }
    matrix = next(item for item in normalized["artifacts"] if item["role"] == "network")
    entries["exomiser.phenotype.random-walk-file-name"] = matrix["files"][0]["name"]

    if len(matrix["files"]) == 2:
        entries["exomiser.phenotype.random-walk-index-file-name"] = matrix["files"][1]["name"]

    for artifact in normalized["artifacts"]:
        for held in artifact["files"]:
            if held["name"].endswith("_clinvar_whitelist.tsv.gz"):
                entries["exomiser." + assembly + ".variant-white-list-path"] = held["name"]

    return "\n".join(key + "=" + value for key, value in entries.items()) + "\n"

