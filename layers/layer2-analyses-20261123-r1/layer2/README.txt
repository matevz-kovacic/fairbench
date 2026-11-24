Layer 2: analyses added after the temporal run was sealed
=========================================================

What this is
------------
Programs that read the saved outputs of the temporal run (candidate r13) and
public original files, and describe those outputs further. They execute no
system on any patient, change nothing in the run and add no data to it. The
layer is not a build candidate: its manifest names the run's source by the
SHA-256 of the run's code manifest and lists every file of the layer.

Everything runs in images built from the run's own source, unchanged
(run-layer2.sh): the r13 component image, which holds the run's analysis
kernel (bootstrap, accounting), its source audit and its Exomiser profile
reader. The container has no network and a read-only root.

Programs
--------
exomiser_tables.py     Exports three tables (disease, disease-phenotype,
                       gene symbols) from every Exomiser phenotype database of
                       the run. Needs the run's Exomiser data (server side).
baseline_originals.py  Fetches the original annotation files of each data
                       state from their public locations and accepts each
                       only with the hash the run recorded.
deposit_files.py       Fetches the two files of the public deposit that
                       Analysis D reads, from the locations and with the
                       sizes and hashes pinned in the run's source.
analysis_c.py          Analysis C: per system, the patient's status at the
                       baseline (causal gene annotated or not, on the
                       original files and as the tool saw it) against the
                       provenance class of the final association; accuracy
                       and contribution by status, class and cell.
analysis_e.py          Analysis E: paired differences between systems on
                       identical patients; patients with and without
                       exclusive own-publication support; the resource step
                       into February 2026; systems against controls.
analysis_d.py          Analysis D: the run's Exomiser arm against the public
                       deposit's Exomiser outputs for the patients in both,
                       at the data state of release 2508: phenotype scores of
                       the causal gene to the deposit's printed precision,
                       ranks described, inputs compared.
removal_displays.py    Tables and macros of the sealed Phrank removal
                       execution, from its verified outputs.
layer2_displays.py     Tables and macros of Analyses C, E and D, from their
                       verified outputs.
tests/                 Unit tests on synthetic records (no data needed).

Order
-----
1. exomiser_tables.py (server), baseline_originals.py, deposit_files.py
   -> the materials directory.
2. analysis_c.py, then analysis_e.py (reads Analysis C and the removal
   execution's two records), then analysis_d.py.
3. removal_displays.py, layer2_displays.py.

Each analysis writes its tables and a verification.json that names the code
and every input by SHA-256. Called again with --verify, it recomputes all of
its tables in a scratch directory and requires them, and the record, to be
identical.

  LAYER2_RUN=<release directory of the run> LAYER2_MATERIALS=<materials>
  LAYER2_OUTPUT=<output> LAYER2_CODE=<this directory>
  run-layer2.sh tests
  run-layer2.sh analysis_c.py            run-layer2.sh analysis_c.py --verify
  run-layer2.sh analysis_e.py            run-layer2.sh analysis_e.py --verify
  run-layer2.sh analysis_d.py            run-layer2.sh analysis_d.py --verify
  python -I layer2_displays.py <output> <new directory>
  python -I removal_displays.py <execution directory> <new directory>

What it does not do
-------------------
No rerun of any system; no number of the temporal run is recomputed in
another way and then replaced. Where a layer-2 table overlaps one of the
run's own tables the two are compared, and the comparison is recorded.
Analysis D compares phenotype scores at one recent release used as shipped;
it says nothing about the conversion of older releases, and its ranks are
described, not tested.
