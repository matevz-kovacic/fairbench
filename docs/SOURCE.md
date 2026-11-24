# The source in `study/` and the source of the reported run

## What the run froze

Before any scoring, the reported run recorded the identity of its source:
the SHA-256 of its `code-manifest.json`, which lists every source file with
its size and SHA-256.

```
e9a55f2e08846fe9fb6d3c4d3653184c021f6fd2849de0ab17dffb633ad26ceb
```

The run's freeze record (`rerun-freeze.json`, released with the results)
holds this value, and so does every later record that names the source.

## What `study/` is

`study/` is that source with the changes in the table below. Of the
630 files the run froze, 625 are here byte for
byte. No file that takes part in acquisition, scoring or analysis differs.

| File | Here | Why |
| --- | --- | --- |
| `code/CAUSA-AGENT-HANDOFF.txt` | not included | an internal working note of the authors; no command reads it and no image contains it |
| `paper/build/manuscript.tex`, `paper/results-work/supplementary.tex` | the final text | the manuscript sources the claim audit binds to; the frozen source held the text of 18 November 2026 |
| `paper/README.txt` | not included | a note on the earlier text |
| `paper/` (27 further files) | added | the generated tables and values the text includes, the script that draws the figures, the typeface of the figures with its licence text; handed over with the final text, and not held by the frozen source (`release/manuscript-freeze.json`) |
| `code/release_tools/manuscript-claims.json` | re-bound to the final text | the audit binds to the manuscript's bytes; no command of acquisition, scoring or analysis reads it |

`release/source-equivalence.json` lists every file of the frozen source with
its SHA-256 and its state here. The manifest of the frozen source itself is
kept as `release/sealed/frozen-source-manifest.json`; its SHA-256 is the
value above.

Because the file list differs, `study/code-manifest.json` has another
SHA-256:

```
b0632042698986043212bdb352cd5cf62ef614295b2678da9b97b8d359ff0c95
```

A main experiment made from `study/` freezes this value.

## What this means for the layers

The removal layer refuses to run against a main experiment made from any
source other than the one its manifest names. The layer that produced the
reported result names the frozen source; its manifest is kept, unchanged, as
`release/sealed/phrank-removal-20261119-r1.removal-manifest.json`.

The manifest in `layers/phrank-removal-20261119-r1/` names the public source instead, so that the layer
runs against a main experiment made from `study/`. It differs from the sealed manifest in that one
value and lists the same files with the same SHA-256.

The follow-up analyses make no such check. Their manifest
(`layers/layer2-analyses-20261123-r1/layer2-manifest.json`) names the frozen
source as the run they were made for, which is a statement about the reported
results and stays as it is.

## Statements inside `study/` that describe an earlier moment

The files under `study/` were frozen before the run started. A few of them
speak about the run in the future tense: `study/README.md` and
`study/code/release_tools/release-status.json` say that the complete run had
not yet been performed. That was true when they were frozen. The run's
outcome is recorded in `release/run-identity.json`.
