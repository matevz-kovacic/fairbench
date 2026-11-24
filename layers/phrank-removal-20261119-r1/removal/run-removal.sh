#!/usr/bin/env bash
# Launcher of the sealed Phrank source-removal execution.
#
# It builds nothing. Every step runs in an image the temporal (clean) run
# built and used, with this layer's code mounted read-only: the Phrank image
# for the execution, the source-proof image for the verification and tables.
# The clean run's tree is mounted read-only and is never written to.
#
#   run-removal.sh check     identities only: layer files, clean run finished,
#                            images are the ones the clean run recorded
#   run-removal.sh acquire   fetch the Phrank source and hp.obo by their
#                            recorded identities (the only step with network)
#   run-removal.sh run [--publication PMID:n ...] [--rehearsal]
#                            the execution; with options it is a bounded or
#                            rehearsal run and is marked as such in every record
#   run-removal.sh verify    independent verification of the execution's records
#   run-removal.sh tables    result tables from the verified cases
#
# Environment (all paths absolute):
#   CLEAN_RUN   the clean run's release directory        e.g. /fairbench/release
#   CLEAN_OPS   the clean run's operations directory     e.g. /fairbench/operations
#   REMOVAL     a directory of this execution's own      e.g. /fairbench/removal
#               (work/, output/, verification/, tables/, records/ are made in it)
#   REMOVAL_LAYER, REMOVAL_PYTHON  optional: the layer directory and the host
#               Python, where the defaults do not fit (a Windows workstation)
#   REMOVAL_WORKERS  worker processes of the execution   default 16
#   REMOVAL_CPUS, REMOVAL_MEMORY  container limits       default 24, 96g
#   REMOVAL_ALLOW_UNFINISHED=1    for a REHEARSAL against a stand-in tree only:
#               skip the two checks that need a finished clean run (its queue
#               record and its recorded image identities). `run` then requires
#               --rehearsal or --publication.
set -euo pipefail
action="${1:-}"; shift || true
: "${CLEAN_RUN:?}" "${CLEAN_OPS:?}" "${REMOVAL:?}"
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# REMOVAL_LAYER names the layer directory explicitly where the shell's own
# path form is not the one Docker and Python need (a Windows workstation).
layer="${REMOVAL_LAYER:-$(dirname -- "$here")}"
here="$layer/removal"
workers="${REMOVAL_WORKERS:-16}"; cpus="${REMOVAL_CPUS:-24}"; memory="${REMOVAL_MEMORY:-96g}"
unfinished="${REMOVAL_ALLOW_UNFINISHED:-0}"
python="${REMOVAL_PYTHON:-python3}"

case "$action" in check|acquire|run|verify|tables) ;; *) echo "usage: run-removal.sh {check|acquire|run|verify|tables}" >&2; exit 2 ;; esac
for path in "$CLEAN_RUN" "$CLEAN_OPS" "$REMOVAL" "$layer"; do
  case "$path" in /*|[A-Za-z]:/*) ;; *) echo "paths must be absolute: $path" >&2; exit 2 ;; esac
done
case "$REMOVAL/" in "$CLEAN_RUN"/*) echo "REMOVAL must not lie inside the clean run's release directory" >&2; exit 2 ;; esac
mkdir -p "$REMOVAL/records"

# 1. The layer is the one its manifest describes, and it names the clean run's source.
"$python" - "$layer" "$CLEAN_RUN" <<'PY'
import hashlib, json, sys
from pathlib import Path
layer, clean = Path(sys.argv[1]), Path(sys.argv[2])
manifest = json.loads((layer / "removal-manifest.json").read_text(encoding="utf-8"))
def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
found = {path.relative_to(layer).as_posix() for path in layer.rglob("*")
         if path.is_file() and path.name != "removal-manifest.json" and "__pycache__" not in path.parts}
assert found == set(manifest["files"]), "layer files differ from the manifest: %s" % sorted(found ^ set(manifest["files"]))
for name, identity in manifest["files"].items():
    assert sha(layer / name) == identity["sha256"], "changed layer file: " + name
base = sha(clean / "code-manifest.json")
assert base == manifest["base"]["source_manifest_sha256"], "this layer was made for another source than the clean run's: " + base
print("layer %s: %d files as in its manifest; base source %s" % (manifest["tag"], len(manifest["files"]), base[:16]))
PY

# 2. The clean run is finished and frozen for that source.
freeze="$CLEAN_RUN/results/release-checks/rerun-freeze.json"
"$python" - "$CLEAN_OPS/queue-status.json" "$freeze" "$CLEAN_RUN/code-manifest.json" "$unfinished" <<'PY'
import hashlib, json, sys
from pathlib import Path
queue, freeze, manifest, unfinished = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] == "1"
if unfinished:
    print("REHEARSAL: the clean run's queue record and freeze are not checked")
else:
    state = json.loads(queue.read_text())
    open_jobs = sorted(name for name, record in state["jobs"].items() if record["status"] != "complete")
    assert state["status"] == "complete" and not open_jobs, "the clean run is not finished: %s %s" % (state["status"], open_jobs)
    record = json.loads(freeze.read_text())
    with manifest.open("rb") as stream:
        source = hashlib.file_digest(stream, "sha256").hexdigest()
    assert record["status"] == "frozen_before_native_rerun" and record["identity"]["source_manifest_sha256"] == source, "freeze and source differ"
    print("clean run complete: %d jobs; frozen %s for source %s" % (len(state["jobs"]), record["frozen_utc"], source[:16]))
PY
if [ "$unfinished" != 1 ] && systemctl list-units --no-legend --plain --state=active 'fairbench-run-*' 2>/dev/null | grep -q .; then
  echo "a unit of the clean run is still active" >&2; exit 1
fi

# 3. The images are the ones the clean run recorded for itself.
images="$("$python" - "$CLEAN_RUN/compose.yaml" "$CLEAN_OPS/server-images.json" "$unfinished" "$REMOVAL/records/removal-images.json" <<'PY'
import json, subprocess, sys
from pathlib import Path
services = json.loads(Path(sys.argv[1]).read_text())["services"]
unfinished = sys.argv[3] == "1"
recorded = {} if unfinished else json.loads(Path(sys.argv[2]).read_text())
found = {}
for name in ("phrank", "source-proof"):
    tag = services[name]["image"]
    info = json.loads(subprocess.check_output(["docker", "image", "inspect", tag]))[0]
    found[name] = {"tag": tag, "id": info["Id"], "layers": info["RootFS"]["Layers"]}
    if not unfinished:
        assert recorded[name]["tag"] == tag and recorded[name]["id"] == info["Id"], "image differs from the clean run's record: " + name
Path(sys.argv[4]).write_text(json.dumps({"images": found, "compared_with_clean_run_record": not unfinished}, indent=2) + "\n")
print(found["phrank"]["tag"], found["source-proof"]["tag"])
PY
)"
phrank_image="${images%% *}"; proof_image="${images##* }"
echo "images: $phrank_image | $proof_image"

# One line per step in the execution's own records: which layer did what, when,
# and whether the clean run's records were checked first.
note() {
  "$python" - "$layer" "$REMOVAL/records/launcher-log.jsonl" "$action" "$1" "$unfinished" <<'PY'
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path
manifest = Path(sys.argv[1]) / "removal-manifest.json"
entry = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": sys.argv[3], "status": sys.argv[4],
         "layer": json.loads(manifest.read_text(encoding="utf-8"))["tag"],
         "layer_manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
         "clean_run_records_checked": sys.argv[5] != "1"}
with Path(sys.argv[2]).open("a", encoding="utf-8", newline="\n") as stream:
    stream.write(json.dumps(entry, sort_keys=True) + "\n")
PY
}
[ "$action" = check ] && { note completed; echo "REMOVAL_CHECK_OK $(date -u +%FT%TZ)"; exit 0; }
note started

mkdir -p "$REMOVAL/work" "$REMOVAL/output" "$REMOVAL/verification" "$REMOVAL/tables"
common=(--rm --init --cpus "$cpus" --memory "$memory")
case "$action" in
  acquire|run)
    mounts=(-v "$CLEAN_RUN/results/native/main/phrank:/app/results/phrank:ro"
            -v "$CLEAN_RUN/data/patients:/app/data/patients:ro"
            -v "$CLEAN_RUN/data/source-proof:/proof-inputs:ro"
            -v "$CLEAN_RUN/code/release_tools:/release:ro"
            -v "$here:/removal:ro"
            -v "$REMOVAL/work:/proof-work" -v "$REMOVAL/output:/output")
    entry=(--entrypoint python3 "$phrank_image" -B /release/acquisition_entry.py --write-root /proof-work --write-root /output --
           python3 -B /removal/phrank_removal.py)
    if [ "$action" = acquire ]; then
      docker run "${common[@]}" "${mounts[@]}" "${entry[@]}" acquire
      note completed
      echo "REMOVAL_ACQUIRED $(date -u +%FT%TZ)"
    else
      extra=("$@")
      if [ "$unfinished" = 1 ]; then
        case " ${extra[*]:-} " in *" --rehearsal "*|*" --publication "*) ;; *) echo "a run against an unfinished clean run must be a rehearsal" >&2; exit 2 ;; esac
      else
        mounts+=(-v "$freeze:/clean-freeze.json:ro")
        extra+=(--clean-freeze /clean-freeze.json)
      fi
      docker run "${common[@]}" --network none "${mounts[@]}" "${entry[@]}" run --workers "$workers" "${extra[@]}"
      note completed
      echo "REMOVAL_RUN_DONE $(date -u +%FT%TZ)"
    fi ;;
  verify)
    docker run "${common[@]}" --network none --read-only --tmpfs /tmp \
      -v "$here:/removal:ro" -v "$REMOVAL/output:/execution:ro" -v "$CLEAN_RUN/data/source-proof:/proof-inputs:ro" \
      -v "$CLEAN_RUN/results/native/main/phrank:/runs/phrank:ro" -v "$REMOVAL/verification:/output" \
      --entrypoint python "$proof_image" -B /removal/removal_verify.py
    note completed
    echo "REMOVAL_VERIFIED $(date -u +%FT%TZ)" ;;
  tables)
    docker run "${common[@]}" --network none --read-only --tmpfs /tmp \
      -v "$here:/removal:ro" -v "$REMOVAL/verification:/verification:ro" -v "$REMOVAL/tables:/output" \
      --entrypoint python "$proof_image" -B /removal/removal_tables.py
    note completed
    echo "REMOVAL_TABLES_DONE $(date -u +%FT%TZ)" ;;
esac
