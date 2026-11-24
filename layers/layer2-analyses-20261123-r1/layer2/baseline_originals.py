"""Layer 2, Analysis C: re-acquire the ORIGINAL annotation files of every data state.

The scoring arms delete each state's downloaded originals after use, but record
the SHA-256 and size of every file they consumed. The baseline lookup of
Analysis C must read the originals, not a converted or normalized file. This
program lists, from the temporal run's own records, the gene and disease
annotation files each state of the Phrank, Phen2Disease and LIRICAL arms
consumed, fetches each distinct file again from the location the run recorded,
and accepts it only if its size and SHA-256 equal what the run recorded after
its own download. A file that differs stops the program; nothing is
substituted.

  python -I baseline_originals.py RUN_RESULTS MATERIALS

  RUN_RESULTS  the temporal run's result directory (.../release/results)
  MATERIALS    a directory of this layer's own; files go to
               MATERIALS/originals/<release>/<name>, the record to
               MATERIALS/originals.json

Public files only; the requests carry nothing about the project. Resumable: a
file already present with the recorded SHA-256 is not fetched again.
"""
import hashlib
import json
import sqlite3
import sys
import time
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

WANTED = {"phrank": ("genes_to_phenotype.txt",), "phen2disease": ("genes_to_phenotype.txt",),
          "lirical": ("genes_to_disease.txt", "phenotype.hpoa")}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def recorded_sources(status):
    """name -> {sha256, bytes} as the arm recorded it for one state, for both record layouts."""
    provenance = status.get("provenance", {})
    found = {}
    for name, value in provenance.get("sources", {}).items():
        found[name] = value
    for name, value in provenance.items():
        if isinstance(value, dict) and isinstance(value.get("source"), dict) and "sha256" in value["source"]:
            found[name] = value["source"]
    return found


def listing(results):
    rows = []
    for system, names in WANTED.items():
        stores = list((Path(results) / "native" / "main" / system).glob("*/results.sqlite"))
        require(len(stores) == 1, "Ambiguous or missing result directory: " + system)
        directory = stores[0].parent
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        intervals = manifest["freeze"]["provenance"]["datasets"]["intervals"]
        with closing(sqlite3.connect("file:" + stores[0].as_posix() + "?mode=ro", uri=True)) as connection:
            statuses = {dataset: json.loads(status) for dataset, status in connection.execute("SELECT dataset_id, status FROM datasets")}
        require(set(statuses) == {interval["id"] for interval in intervals}, "States of the plan and of the store differ: " + system)
        for interval in intervals:
            resources = interval.get("resources") or interval["hpo"]["resources"]
            release = interval.get("release") or interval["hpo"]["id"]
            held = recorded_sources(statuses[interval["id"]])
            for name in names:
                require(name in resources and name in held, "No record of %s for %s %s" % (name, system, interval["id"]))
                rows.append({"system": system, "state": interval["id"], "release": release, "name": name, "url": resources[name]["url"],
                             "recorded_bytes": held[name]["bytes"], "recorded_sha256": held[name]["sha256"],
                             "store_manifest_sha256": sha(directory / "manifest.json")})
    return rows


def fetch(url, target):
    for attempt in range(5):
        try:
            digest, size = hashlib.sha256(), 0
            request = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})
            partial = target.with_name(target.name + ".partial")
            with urllib.request.urlopen(request, timeout=180) as response, partial.open("wb") as stream:
                for block in iter(lambda: response.read(1 << 20), b""):
                    digest.update(block)
                    size += len(block)
                    stream.write(block)
            return partial, digest.hexdigest(), size
        except OSError as error:
            print("retry %d %s: %s %s" % (attempt + 1, url, type(error).__name__, error), flush=True)
            time.sleep(15 * (attempt + 1))
    raise SystemExit("Could not fetch " + url)


def main():
    results, materials = Path(sys.argv[1]), Path(sys.argv[2])
    rows = listing(results)
    files = {}
    for row in rows:
        key = (row["release"], row["name"])
        held = files.setdefault(key, row)
        require((held["recorded_sha256"], held["recorded_bytes"], held["url"]) == (row["recorded_sha256"], row["recorded_bytes"], row["url"]),
                "Two arms recorded different bytes or locations for one release file: %s %s" % key)
    print("states %d | distinct files %d | bytes %d" % (len(rows), len(files), sum(row["recorded_bytes"] for row in files.values())), flush=True)
    acquired = {}
    for (release, name), row in sorted(files.items()):
        target = materials / "originals" / release / name
        target.parent.mkdir(parents=True, exist_ok=True)
        reused = target.is_file() and target.stat().st_size == row["recorded_bytes"] and sha(target) == row["recorded_sha256"]
        if not reused:
            partial, digest, size = fetch(row["url"], target)
            require(digest == row["recorded_sha256"] and size == row["recorded_bytes"],
                    "The file fetched now is not the one the run consumed: %s/%s (%s, %d bytes)" % (release, name, digest, size))
            partial.replace(target)
        acquired[release + "/" + name] = {"url": row["url"], "bytes": row["recorded_bytes"], "sha256": row["recorded_sha256"],
                                           "equals_the_run_record": True, "fetched_now": not reused}
        print("%s %s/%s %d" % ("kept" if reused else "ok  ", release, name, row["recorded_bytes"]), flush=True)
    record = {"status": "passed", "completed_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "rule": "Each file was fetched from the location the temporal run recorded and accepted only with the size and SHA-256 that run recorded.",
              "program_sha256": sha(Path(__file__)), "states": rows, "files": acquired}
    (materials / "originals.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"status": "passed", "states": len(rows), "files": len(acquired)}))


if __name__ == "__main__":
    main()
