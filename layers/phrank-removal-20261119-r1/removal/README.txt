Phrank source-removal layer
===========================
A separate, sealed execution that accompanies the temporal experiment. It is
not part of the temporal rerun (whose plan excludes an annotation-removal
intervention) and it changes no file of that run or of its source.

Question. At the fixed final resource release, with the patients, the
implementation and the scoring rule of the temporal experiment: how does
Phrank's causal-gene credit change when the phenotype associations that only
the patient's own publication supports are removed? The operation, the
population, the outcomes and the gates are fixed in removal-plan.json.

What runs where
---------------
Nothing is built. Each step runs in an image that the temporal run built and
used, with this directory mounted read-only.

  phrank_removal.py   in the temporal run's Phrank image. For every accepted
                      patient it scores the final release twice: as published,
                      and after the removal for the patient's publication (one
                      model per publication). It uses source_removal.py for the
                      removal and, unchanged, the temporal experiment's own
                      normalizer, native Phrank session, independent reference
                      calculation, measurement and cell store.
  source_removal.py   the preserved filter, byte for byte.
  removal_verify.py   in the temporal run's source-proof image. Scores nothing.
                      Checks the execution's records against the release's own
                      provenance audit and against the temporal run's cells.
                      For every publication it rebuilds, from the audit's
                      table alone, the file of (term, gene) pairs Phrank was
                      given and requires the recorded SHA-256. It writes
                      cases.csv: one row per patient with the three credits as
                      exact fractions.
  removal_tables.py   in the same image. Accuracies, paired differences with
                      publication-cluster intervals, and the table of
                      directions (historical against removal), from cases.csv.
  run-removal.sh      the launcher; its header lists the steps and paths.
  tests/              unit tests and a synthetic world; no provider data.

Order
-----
  1. The temporal run has completed its final verification.
  2. run-removal.sh check      layer, clean run and images are the expected ones
  3. run-removal.sh acquire    Phrank 1.6 and hp.obo, to their recorded hashes
  4. run-removal.sh run        writes the freeze before any scoring
  5. run-removal.sh verify
  6. run-removal.sh tables

What the execution refuses
--------------------------
It stops, before or during scoring, if the Phrank source in the image differs
from the inventory the temporal run recorded; if the published release does
not normalize to the files the temporal run recorded; if any cohort patient's
untreated cell differs from the temporal run's final-state cell; if a filter
count does not recombine; if a score is not confirmed by the independent
reference; or if an output directory was frozen for other inputs. A model
that cannot be built stops the execution; it is never scored as a failure.

A causal gene that is no longer a candidate after a successfully executed
removal is a valid result with zero credit and stays in the denominator.

Rows and models
---------------
The removal acts on rows of the gene file (gene, term, disease). Phrank reads
the distinct (term, gene) pairs. A removed row whose pair the same gene still
carries through another disease therefore leaves the model as published: a
publication can lose rows without any change to its model or to a cell. The
records keep both counts (publications that lost a row, models that changed),
and the verification decides for itself, from the audit's table, which models
changed.

Records
-------
The launcher adds one line per step to records/launcher-log.jsonl in the
execution's own directory (step, time, layer tag and the SHA-256 of the layer
manifest) and writes the identities of the two images to
records/removal-images.json.

Rehearsals
----------
run --rehearsal (stand-in inputs) and run --publication (a bounded set) are
for testing. Every record they write says so, and the launcher and the
verification never treat them as the sealed execution. No number from a
rehearsal is a result.

Tests
-----
In the Phrank image (PHRANK_TEST_ARCHIVE = the pinned phrank-1.6.tar.gz):
  python3 -B -m unittest discover -s /removal/tests
  python3 -B /removal/tests/fixture_world.py /fixture      (synthetic execution)
In the source-proof image (REMOVAL_FIXTURE=/fixture):
  python -B -m unittest discover -s /removal/tests -p test_removal_verify.py
