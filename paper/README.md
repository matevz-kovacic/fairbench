# The manuscript

- `build/manuscript.pdf`
- `results-work/supplementary.pdf`
- `results-work/figures/`: the figure files the text includes (6 files)
- `draw_figures.py`: draws the figures again from the tables of a run (`../REPRODUCE.md`, section 6)

These are the files of the frozen manuscript as compiled. Their sources are in `../study/paper/` (29
files: the TeX sources; the generated tables and values the text includes, the script that draws the
figures, the typeface of the figures with its licence text). `../release/manuscript-freeze.json`
lists every file with its SHA-256 and, for each generated table, the result file that has the same
bytes.

The files are here and not beside their sources because the source check of `study/` refuses any PDF
below `study/` (`../docs/EXCLUSIONS.md`). They lie at the same paths below `paper/` as their sources
below `study/paper/`, because the two documents link to each other by relative path.

## Compiling the sources

The manuscript uses the document class `sn-jnl` of the Springer Nature LaTeX template for journal
articles. The class is not part of this repository; the publisher distributes it. We used the
package that the publisher labels "December 2024 version":

- Page: <https://www.springernature.com/gp/authors/campaigns/latex-author-support>,
  link "Download the journal article template package (December 2024 version)".
- The package is a zip archive of 901,814 bytes with SHA-256
  `812e76dcaa9c28dc1bff1fb6065d51729b67d4ea140552a05088317414a3ecae`.
- It unpacks to `sn-article-template/`. The manuscript needs one file of it, `sn-jnl.cls`
  (SHA-256 `36d0c3273a59d48dc6a9c7b080dfa1ec50dc10229d8751568d1f2e490ffa5ecc`).
  The class identifies itself as `2019/11/18 v0.1`.

The supplement uses the standard class `article`.

Work on a copy outside `study/`: a file added below `study/` makes its source check fail. From the
root of this repository:

```sh
WORK=/your/work                                # a new directory outside study/
TEMPLATE=/your/download/sn-article-template    # the unpacked template package
mkdir -p "$WORK/out"
cp -r study/paper/. paper/build paper/results-work "$WORK"/
cp "$TEMPLATE/sn-jnl.cls" "$WORK/build/"
cd "$WORK"
export TEXINPUTS="$WORK/out:"
for round in 1 2 3; do
  (cd results-work && pdflatex -interaction=nonstopmode -halt-on-error -output-directory=../out supplementary.tex)
  (cd build && pdflatex -interaction=nonstopmode -halt-on-error -output-directory=../out manuscript.tex)
done
```

Each document is compiled in its own directory, because its `\input` and figure paths start there.
Both write into one output directory, and that directory is on the TeX input path, because each
document reads the other's `.aux` file for the references between them. The rounds settle those
references. The compiled documents are `out/manuscript.pdf` and `out/supplementary.pdf`.

We followed these steps on our workstation, with the engine that made the two PDFs in this directory
(MiKTeX-pdfTeX 4.23 (MiKTeX 25.12)) and with no other file of the template than the class. Both
documents compiled, no reference was left undefined, and each came out with the number of pages (22
and 23) and the text of its PDF here. `../release/manuscript-compile-check.json` is the record.
