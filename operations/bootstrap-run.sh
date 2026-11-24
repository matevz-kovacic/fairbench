#!/bin/bash
# Prepare one run directory from the candidate archive and start its scheduler.
# Used unchanged for the bounded pilot and for the clean run; only the
# environment below differs. A run directory is never reused.
set -euo pipefail
: "${RUN_ROOT:?}" "${RUN_OPS:?}" "${RUN_ZIP:?}" "${RUN_ZIP_SHA256:?}" "${RUN_PREFIX:?}"
: "${RUN_PLAN:?}" "${RUN_ACCEPTANCE:?}" "${RUN_SCHEDULER:?}"

echo "BOOTSTRAP_START $(date -u +%FT%TZ)"
printf '%s  %s\n' "$RUN_ZIP_SHA256" "$RUN_ZIP" | sha256sum -c -
test ! -e "$RUN_ROOT"
mkdir -p "$RUN_OPS"
python3 - "$RUN_ZIP" "$RUN_ROOT" <<'PY'
from pathlib import Path
import sys
import zipfile
archive, root = sys.argv[1], Path(sys.argv[2])
with zipfile.ZipFile(archive) as source:
    for info in source.infolist():
        assert (root / info.filename).resolve().is_relative_to(root.resolve()), info.filename
    source.extractall(root)
print("extracted", sum(1 for path in root.rglob("*") if path.is_file()), "files")
PY
cp "$RUN_ACCEPTANCE" "$RUN_OPS/acceptance.json"
cp "$RUN_PLAN" "$RUN_OPS/plan.json"
cp "$RUN_SCHEDULER" "$RUN_OPS/run_queue_v3.py"
cd "$RUN_ROOT"

echo "=== build every image from the candidate source ==="
bash code/release_tools/review.sh build > "$RUN_OPS/bootstrap-build.log" 2>&1
tail -n 3 "$RUN_OPS/bootstrap-build.log"

echo "=== source inventory ==="
bash code/release_tools/review.sh check

echo "=== release and acquisition-ownership tests on this host ==="
docker compose -f compose.yaml run --rm --no-deps --entrypoint python reviewer \
  -B -m unittest discover -s /opt/release -p test_release.py > "$RUN_OPS/bootstrap-release-tests.log" 2>&1
tail -n 3 "$RUN_OPS/bootstrap-release-tests.log"
reviewer=$(python3 -c "import json; print(json.load(open('compose.yaml'))['services']['reviewer']['image'])")
docker run --rm --network none --entrypoint python "$reviewer" \
  -B -m unittest discover -s /opt/release -p test_acquisition_entry.py > "$RUN_OPS/bootstrap-ownership-tests.log" 2>&1
tail -n 3 "$RUN_OPS/bootstrap-ownership-tests.log"

echo "=== freeze the plan before any scoring ==="
bash code/release_tools/review.sh freeze

python3 - "$RUN_ROOT" "$RUN_OPS" <<'PY'
import json
from pathlib import Path
import subprocess
import sys
root, operations = Path(sys.argv[1]), Path(sys.argv[2])
images = {}
for name, service in json.loads((root / "compose.yaml").read_text())["services"].items():
    info = json.loads(subprocess.check_output(["docker", "image", "inspect", service["image"]]))[0]
    images[name] = {"tag": service["image"], "id": info["Id"], "bytes": info["Size"]}
(operations / "server-images.json").write_text(json.dumps(images, indent=2) + "\n")
print("recorded", len(images), "service images")
PY

echo "=== start the scheduler ==="
systemd-run --quiet --unit="$RUN_PREFIX-queue" --property=Restart=on-failure --property=RestartSec=30 \
  --property=KillMode=process python3 "$RUN_OPS/run_queue_v3.py" \
  --root "$RUN_ROOT" --operations "$RUN_OPS" --plan "$RUN_OPS/plan.json" --unit-prefix "$RUN_PREFIX"
echo "BOOTSTRAP_COMPLETE $(date -u +%FT%TZ)"
