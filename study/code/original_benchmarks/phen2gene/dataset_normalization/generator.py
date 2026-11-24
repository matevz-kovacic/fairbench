"""
Unit: original_benchmarks.phen2gene.dataset_normalization.generator
Layer: Adapter
Purpose: Run the unchanged author generator and regenerate score tables/weights.
Contract: Prefix outputs belong here and are deleted in finally, including on
          timeout. No stale output can supply a failed term's result.
"""

import csv
import hashlib
import io
import math
import os
import signal
import subprocess

import numpy as np

from common import files


def generate(work, term):
    prefix = term.replace(":", "_")
    environment = {**os.environ, "PERL5LIB": str(work / "modules"), "PERL_HASH_SEED": "0", "PERL_PERTURB_KEYS": "0"}
    command = ["perl", "disease_annotation.pl", term, "-p", "-ph", "-logistic", "-out", prefix]
    failure = None

    try:
        process = _invoke(command, work, environment)

        if process.returncode:
            raise RuntimeError("Native generator failed for " + term + ": " + process.stderr[-6000:])

        values = read(work / prefix)
        values["log_sha256"] = hashlib.sha256((process.stdout + process.stderr).encode()).hexdigest()

        return values

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files([path for path in work.glob(prefix + "*") if path.is_file()], failure=failure)


def _invoke(command, work, environment):
    with subprocess.Popen(command, cwd=work, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt") as process:
        try:
            stdout, stderr = process.communicate(timeout=600)

        except BaseException:
            if os.name == "nt":
                process.kill()

            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)

                except ProcessLookupError:
                    pass

            process.communicate()
            raise

    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def read(prefix):
    final = prefix.with_suffix(".final_gene_list")
    raw_path = prefix.with_suffix(".predicted_gene_scores")

    if not final.exists():
        # Native output explicitly distinguishes no evidence from a crashed process.
        seed = prefix.with_suffix(".seed_gene_list")

        if seed.exists() and len(seed.read_text(encoding="utf-8").splitlines()) <= 1:
            return {"table": "Rank\tGene\tID\tScore\tStatus\n", "weight": 0.0, "candidate_count": 0}

        raise ValueError("Native generator did not produce its expected output: " + str(prefix))

    with final.open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))

    if not rows:
        return {"table": "Rank\tGene\tID\tScore\tStatus\n", "weight": 0.0, "candidate_count": 0}

    raw = {}

    for line in raw_path.read_text(encoding="utf-8").splitlines():
        if "\tNormalized score:" in line:
            fields = line.split("\t")
            raw[fields[0]] = float(fields[2])

    if set(raw) != {row["Gene"] for row in rows}:
        raise ValueError("Native raw and normalized gene identities differ")

    values = np.asarray([float(row["Score"]) for row in rows], dtype=np.float64)
    centered = values - values.mean()
    variance = float(np.mean(centered ** 2))
    skew = float(np.mean(centered ** 3)) / variance ** 1.5 if variance else 0.0

    if not math.isfinite(skew) or any(not math.isfinite(value) for value in raw.values()):
        raise ValueError("Nonfinite native scores or regenerated term weight")

    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
    writer.writeheader()

    for row in rows:
        writer.writerow({**row, "Score": f"{raw[row['Gene']]:.4g}"})

    return {"table": stream.getvalue(), "weight": float(f"{skew:.2f}"), "candidate_count": len(rows),
            "weight_recipe": "Population skewness of native normalized output, rounded to two decimals",
            "score_recipe": "Native raw scores rounded to four significant figures"}
