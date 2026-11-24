"""Validate explicit patient providers and required files at the configuration boundary."""

import re

from .sources import filename


def read(profile):
    section = profile.get("patients")

    if not isinstance(section, dict) or not isinstance(section.get("sources"), list) or not section["sources"]:
        raise ValueError("patients.sources must be a nonempty list")

    result = []
    names = set()

    for source in section["sources"]:
        if not isinstance(source, dict) or re.fullmatch(r"[a-z][a-z0-9_]*", str(source.get("name", ""))) is None:
            raise ValueError("Patient source name must be a portable lowercase identifier")

        if source["name"] in names:
            raise ValueError("Patient source names must be unique")

        names.add(source["name"])

        match source.get("kind"):
            case "github_release":
                if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(source.get("repository", ""))) is None:
                    raise ValueError("GitHub patient source must specify owner/repository")

                if any(part in (".", "..") for part in source["repository"].split("/")):
                    raise ValueError("GitHub patient source must specify owner/repository")

                fields = {"repository": source["repository"]}

            case "zenodo_record":
                if type(source.get("record")) is not int or source["record"] <= 0:
                    raise ValueError("Zenodo patient source must specify a positive record id")

                fields = {"record": source["record"], "checksums": filename(source.get("checksums"))}

            case _:
                raise ValueError("Unsupported patient-source provider")

        required = source.get("files")

        if not isinstance(required, list) or not required:
            raise ValueError("Patient source must specify the required files")

        required = [filename(name) for name in required]

        if 'expected_version' in source:
            fields['expected_version'] = filename(source['expected_version'])

        if len(required) != len(set(required)) or fields.get("checksums") in required:
            raise ValueError("Patient source filenames must be unique and exclude the checksum list")

        result.append({"name": source["name"], "kind": source["kind"], **fields, "files": required})

    return result
