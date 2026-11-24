# What this release does not contain

The release is code-only: it redistributes no provider's data. This page
lists what is left out of the repository and of the result deposit, and how
each thing is obtained instead.

## Not in the repository

| Left out | Obtained by |
| --- | --- |
| Patient records (Phenopacket Store) | downloaded by `review.sh download`, to the pinned SHA-256 |
| Releases of the Human Phenotype Ontology and its annotations | downloaded by each system for each dated snapshot |
| Exomiser and LIRICAL data releases, model-organism and gene resources | downloaded by each system |
| Engines: Exomiser, LIRICAL, Phrank, Phen2Disease, Phen2Gene | downloaded at their pinned versions |
| The reference genome and background genomes | downloaded by `review.sh download` |
| The data of the reassessed benchmarks | downloaded by each reassessment |
| Container images | built by `review.sh build` (`IMAGES.md`) |
| Result files | written by the commands into `study/results/`; the reported run's are in the deposit |
| Third-party papers, their text, figures and supplements | not needed by any command; the publisher documents behind adjudicated dates are downloaded by `review.sh dates` |
| The document class of the manuscript (`sn-jnl`, Springer Nature LaTeX template for journal articles) | downloaded from the publisher (`paper/README.md`) |

The source check (`review.sh check`) enforces this for `study/`: it refuses
archives, databases, variant files, serialized arrays and models, PDFs, any
file of 1 MiB or more, and any file the manifest does not list.

One input ships with the code because no provider distributes it: the
authors' manually reviewed gene-discovery audit
(`study/code/common/data/authored/`, two files).

Tests use synthetic records. Where a test needs the layout of a provider
file, it uses the provider's header line with invented rows.

## Not in the result deposit

The deposit holds what the experiments measured and derived. It leaves out
every file, and every column, that carries a provider's records:

| Left out | Why |
| --- | --- |
| Downloaded inputs (`study/data/`) | provider data; re-acquired under the pins |
| The per-cell diagnostic payloads of the scoring stores | they embed the systems' native output for the causal gene, which quotes provider records. The released case tables keep every measured column and drop this one. |
| Exports of annotation rows and of database tables made for the source-evidence stages and the follow-up analyses | provider rows |
| Records read from allele and ClinVar stores for the causal-variant audit | provider rows |
| Full native outputs kept for the selected diagnostic traces | provider records |
| The removal experiment's per-publication lists of removed rows | provider rows; the counts per publication are released |
| Logs of the jobs | they name directories of the machine that ran them |

`release/deposit-manifest.json` lists every released file with its size and
SHA-256, and for each derived table the file it was derived from, with that
file's SHA-256 as the reported run verified it.

One exception is deliberate. `records/exomiser-reassessment-evidence/`
holds, for the one case in which our reproduction of a published benchmark
differed from the deposited result, the complete gene-by-gene output that
the benchmark's authors deposited, beside ours, and for every case the rank
of the causal gene in their result. That deposit is licensed CC BY 4.0;
`LICENSE-DATA` gives the attribution.

## What stays with the authors

The complete result tree of the reported run, its operation records and the
evidence archives of the executions are kept by the authors. They were
verified, file by file, against the machine that produced them before that
machine's copy was deleted. They are not part of this release, because they
embed the records described above.
