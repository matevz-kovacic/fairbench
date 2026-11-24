"""Layer 2, Analysis D: fetch the two files of the public deposit that the comparison reads.

The deposit (Zenodo record 22967674, version 2, CC0) holds an independent
group's native Exomiser 14.1.0 outputs on data release 2508 for cases that are
also in our catalogue. Its repository snapshot (answer key, phenopackets,
per-case outputs of the primary set) and its archive of Exomiser outputs are
pinned, by size and SHA-256, in the temporal run's own source
(code/configs/manifest.yaml). This program reads those two pins from that
file, fetches the files from the pinned locations and accepts each only with
the pinned size and SHA-256. Nothing is substituted.

  python -I deposit_files.py SOURCE_MANIFEST MATERIALS

  SOURCE_MANIFEST  code/configs/manifest.yaml of the temporal run's source
  MATERIALS        the layer's materials directory; files go to
                   MATERIALS/deposit/, the record to MATERIALS/deposit.json

Public files; the requests carry nothing about the project. Resumable.
"""
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

WANTED = ("benchmark_repository_snapshot_tar_gz", "benchmark_exomiser_outputs_tar_gz")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def pins(manifest):
    """The entries of the source manifest for the wanted identifiers: url, size, sha256, version, licence."""
    text = Path(manifest).read_text(encoding="utf-8")
    found = {}
    for block in re.split(r"(?m)^- id: ", text)[1:]:
        identifier = block.split("\n", 1)[0].strip()
        if identifier not in WANTED:
            continue
        entry = {key: re.search(r"(?m)^  %s: (.+)$" % key, block) for key in ("url", "size", "sha256", "version", "licence", "path")}
        require(all(entry.values()), "Incomplete pin in the source manifest: " + identifier)
        found[identifier] = {key: match.group(1).strip() for key, match in entry.items()}
        found[identifier]["size"] = int(found[identifier]["size"])
        require(re.fullmatch(r"[0-9a-f]{64}", found[identifier]["sha256"]) and found[identifier]["url"].startswith("https://zenodo.org/"),
                "Unexpected pin in the source manifest: " + identifier)
    require(set(found) == set(WANTED), "The source manifest does not pin both deposit files")
    return found


def fetch(url, target):
    for attempt in range(8):
        try:
            digest, size = hashlib.sha256(), 0
            partial = target.with_name(target.name + ".partial")
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "python-urllib"}), timeout=300) as response, partial.open("wb") as stream:
                for block in iter(lambda: response.read(1 << 20), b""):
                    digest.update(block)
                    size += len(block)
                    stream.write(block)
            return partial, digest.hexdigest(), size
        except (OSError, urllib.error.HTTPError) as error:
            print("retry %d: %s %s" % (attempt + 1, type(error).__name__, error), flush=True)
            time.sleep(30 * (attempt + 1))
    raise SystemExit("Could not fetch " + url)


def main():
    manifest, materials = Path(sys.argv[1]), Path(sys.argv[2])
    folder = materials / "deposit"
    folder.mkdir(parents=True, exist_ok=True)
    record = {}
    for identifier, pin in pins(manifest).items():
        target = folder / Path(pin["path"]).name
        reused = target.is_file() and target.stat().st_size == pin["size"] and sha(target) == pin["sha256"]
        if not reused:
            partial, digest, size = fetch(pin["url"], target)
            require(digest == pin["sha256"] and size == pin["size"], "The file fetched now is not the pinned one: %s (%s, %d bytes)" % (target.name, digest, size))
            partial.replace(target)
        record[target.name] = dict(pin, source_manifest_id=identifier, equals_the_pin=True, fetched_now=not reused)
        print("%s %s %d" % ("kept" if reused else "ok  ", target.name, pin["size"]), flush=True)
    result = {"status": "passed", "completed_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "source_manifest_sha256": sha(manifest), "program_sha256": sha(Path(__file__)), "files": record,
              "rule": "Each file was fetched from the location the temporal run's source pins and accepted only with the pinned size and SHA-256."}
    (materials / "deposit.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"status": "passed", "files": len(record)}))


if __name__ == "__main__":
    main()
