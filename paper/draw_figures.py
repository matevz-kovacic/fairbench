"""Draw the figures of the paper from the figure source tables of a finished run.

usage: python -B draw_figures.py SCRIPT_DIRECTORY TABLES_DIRECTORY OUTPUT_DIRECTORY

SCRIPT_DIRECTORY   study/paper/results-work: figures.py and, if present, its fonts/
TABLES_DIRECTORY   results/release-checks/paper/source-data of a finished run, or the same tables from the deposit
OUTPUT_DIRECTORY   a new or empty directory; receives figures/<name>.pdf, .svg and .png

REPRODUCE.md, section 6, gives the full command, which runs this program in the analysis image.

figures.py was written to sit beside the authors' analysis module and takes five names from it: the systems,
their labels, the Top-k values, the directory of the tables and the directory it writes to. That module reads a
result bundle of the authors' workstation when it is imported, so it cannot be used here. This program supplies
the five names and then runs figures.py unchanged. The display stage of the main experiment does the same for
the earlier copy of the script that it uses (study/code/analysis/fresh_displays.py).
"""
import runpy
import shutil
import sys
import types
from pathlib import Path

SYSTEMS = ["exomiser", "lirical", "phrank", "phen2disease"]
LABELS = dict(zip(SYSTEMS, ["Exomiser", "LIRICAL", "Phrank", "Phen2Disease"]))
KS = [1, 3, 10]


def main(arguments):
    if len(arguments) != 3:
        raise SystemExit(__doc__)
    script, tables, output = (Path(argument).resolve() for argument in arguments)
    if not (script / "figures.py").is_file() or not tables.is_dir():
        raise SystemExit("No figures.py in %s, or no directory %s" % (script, tables))
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise SystemExit("Use a new or empty output directory: " + str(output))
    if (script / "fonts").is_dir():
        # figures.py looks for its typeface beside the place it writes to.
        shutil.copytree(script / "fonts", output / "fonts")
    stand_in = types.ModuleType("analyze")
    stand_in.HERE, stand_in.TABLES = output, tables
    stand_in.SYSTEMS, stand_in.LABELS, stand_in.KS = list(SYSTEMS), dict(LABELS), list(KS)
    sys.modules["analyze"] = stand_in
    runpy.run_path(str(script / "figures.py"), run_name="__main__")
    shutil.rmtree(output / "fonts", ignore_errors=True)
    for path in sorted((output / "figures").iterdir()):
        print(path.name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
