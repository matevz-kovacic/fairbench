# The container images

No image is distributed. The images are built from this repository, and the
release records which images the reported run built and used.

## Building

```sh
cd study
bash code/release_tools/review.sh build
```

`study/compose.yaml` defines 18 services on 14 images. Every Dockerfile
starts from a base image pinned by digest:

| Base | Digest |
| --- | --- |
| `ubuntu:24.04` | `sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac` |
| `python:3.12.12-slim-bookworm` | `sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c` |

Python packages named in a `requirements.txt` are installed at exact
versions. Engines and scientific resources are not part of an image: they are
downloaded at run time into `study/data/` and checked against their pins
(`ACQUISITION.md`).

| Image (`fairbench-release-<name>:code-only-20261116-r13`) | Used by |
| --- | --- |
| `prepare` | patient preparation, date evidence, source-proof acquisition |
| `exomiser`, `lirical`, `phrank`, `phen2disease` | the four systems of the main experiment; Exomiser and LIRICAL also for the source traces; Phrank also for the removal experiment |
| `reassessment-exomiser`, `reassessment-lirical`, `reassessment-phen2disease`, `reassessment-phen2gene` | the reassessed benchmarks |
| `components-exomiser`, `components-lirical` | the component replays; also the follow-up analyses |
| `source-proof` | source classification and its verification; also the removal experiment's verification and tables |
| `analysis` | estimates, tables, figures and their verification |
| `reviewer` | source check, plan, freeze and claim audit |

The tag `code-only-20261116-r13` is the label of the source revision the
reported run used.

## Checking a build

These commands check a build without starting the science:

```sh
cd study
docker compose -f compose.yaml config --quiet
bash code/release_tools/review.sh check
bash code/release_tools/review.sh plan
docker compose -f compose.yaml run --rm --no-deps --entrypoint python reviewer -B -m unittest discover -s /opt/release -p test_release.py -v
docker compose -f compose.yaml run --rm --no-deps --entrypoint python reviewer -B -m unittest discover -s /opt/release -p test_workflow.py -v
docker compose -f compose.yaml run --rm --no-deps --entrypoint python source-proof -B -m unittest discover -s /opt/audit/tests -v
```

`study/code/release_tools/verify_images.py` is the program with which the
authors recorded these and further checks before the run. Its last step
compares against a file of the authors' development tree, so it does not
complete from this repository.

## The images of the reported run

`release/images-as-run.json` lists, for each of the 14 images as it stood on
the machine of the reported run: tag, image identifier, creation time, size,
the layer digests, and the configured environment, entry point and working
directory, and the build steps of its history. The main experiment recorded
the same identifiers itself before scoring, and the removal experiment
refused to start unless the Phrank and source-proof images still had them.

## What a rebuild reproduces, and what it does not

A rebuild gives images with the same files from this repository, on the same
pinned base images, with the same pinned Python packages. `check` verifies
the files of the repository against the manifest, and the downloaded engines
and resources are verified against their pins.

Two things are not pinned: system packages, which come from the base
distribution's archive on the day of the build, and the dependencies that a
pinned Python package brings with it. Image identifiers therefore differ
between builds, and so can the patch level of a system package, the Java
runtime among them.

The reported run recorded the runtimes of its images in its own results:
OpenJDK 21.0.13.0.3 (LIRICAL arm) and Python 3.15.1 (Phrank arm). It did not record the complete package list of its
images.

All 14 images were rebuilt from this tree on 2026-11-24, without the build cache, and compared with
images built from the frozen source on 17 and 18 November 2026. Every file of an image that comes
from this repository was identical, in every image (2,230 files in all), with the exception this
tree declares (`docs/SOURCE.md`): `code/release_tools/manuscript-claims.json` in the analysis and
reviewer images. There the images built from the frozen source hold the frozen file and the rebuilt
images hold the file of this tree. 10 system packages had moved to a newer version, the Java runtime
among them (OpenJDK 21.0.13.1), and 2 Python dependencies (markdown-it-py 4.3.0 for 4.2.0, packaging
26.4 for 26.3). 27 checks that start no experiment passed in the rebuilt images.
`release/image-rebuild-check.json` lists the images, the packages that differed and the checks.

## Package versions are recorded, not pinned

The Dockerfiles are released as the reported run used them. No version pin
was added afterwards: a pin added now would change files the run froze, and
it would name the versions of a later build, not those of the run.

`release/image-packages.json` lists everything installed in each of the 14 images of that rebuild: the
base images, the operating system release, every system package with its version (1,685 entries
over the 14 images), every Python interpreter with its packages, and the Java runtime. It is the
reference for later rebuilds. To compare a build of your own, print the same lists from your images.
The file names the commands; for one image they are:

```sh
I=fairbench-release-exomiser:code-only-20261116-r13
docker run --rm --network none --entrypoint dpkg-query $I -W
docker run --rm --network none --entrypoint /opt/python/bin/python3 $I -m pip list --format=freeze
docker run --rm --network none --entrypoint java $I -version
```

A listed version can be installed again only while the distribution's archive still carries it. The
snapshot archives of Ubuntu and Debian serve the archive as of a date; the images of the reference
rebuild were built on 2026-11-24. We did not build from a snapshot archive.
