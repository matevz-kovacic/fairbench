#!/usr/bin/env bash
# Runs one layer-2 program in an image built from the temporal run's source
# (the r13 component image, which holds the run's analysis kernel, its source
# audit and its Exomiser profile reader), with this layer mounted read-only.
# The temporal run's result tree and the layer's materials are mounted
# read-only; the container has no network and a read-only root, and can write
# only into the output directory.
#
#   run-layer2.sh PROGRAM [ARGUMENT ...]      e.g. run-layer2.sh analysis_c.py
#   run-layer2.sh tests                       the layer's unit tests (no data)
#
# Environment (absolute paths in the form Docker accepts on this machine):
#   LAYER2_RUN        the temporal run's release directory (holds results/)
#   LAYER2_MATERIALS  re-acquired originals and the exported Exomiser tables
#   LAYER2_OUTPUT     output directory of this layer
#   LAYER2_CODE       this directory
#   LAYER2_IMAGE      optional; default the r13 Exomiser component image
set -euo pipefail
: "${LAYER2_RUN:?}" "${LAYER2_MATERIALS:?}" "${LAYER2_OUTPUT:?}" "${LAYER2_CODE:?}"
image="${LAYER2_IMAGE:-fairbench-release-components-exomiser:code-only-20261116-r13}"
program="$1"; shift
export MSYS_NO_PATHCONV=1
if [ "$program" = tests ]; then
  # Unit tests need no data: only this layer, read-only, in the same image.
  exec docker run --rm --init --network none --read-only --tmpfs /tmp -v "$LAYER2_CODE:/layer2:ro" \
    --entrypoint python3 "$image" -B -m unittest discover -s /layer2/tests -v "$@"
fi
exec docker run --rm --init --network none --read-only --tmpfs /tmp --cpus 8 --memory 32g \
  -v "$LAYER2_RUN:/repository:ro" -v "$LAYER2_MATERIALS:/materials:ro" -v "$LAYER2_CODE:/layer2:ro" -v "$LAYER2_OUTPUT:/output" \
  --entrypoint python3 "$image" -B "/layer2/$program" "$@"
