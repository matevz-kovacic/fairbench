"""Record local image/interface tests separately from a full scientific rerun."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root, output = args.candidate.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    records = []
    # Interface/regression checks do not launch the scientific workload. They
    # must run on a developer workstation with fewer CPUs than the rental.
    environment=dict(os.environ,FAIRBENCH_CPUS='4',FAIRBENCH_MEMORY='12g')

    def run(label, command, expected=0):
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",env=environment)
        (output / (label + ".stdout.txt")).write_text(result.stdout, encoding="utf-8")
        (output / (label + ".stderr.txt")).write_text(result.stderr, encoding="utf-8")
        record = {"label": label, "command": command, "exit_code": result.returncode, "expected_exit_code": expected}
        records.append(record)
        print(label, result.returncode, flush=True)
        if result.returncode != expected:
            raise RuntimeError(label + ": " + result.stderr[-2000:] + result.stdout[-1000:])
        return result.stdout

    compose = ["docker", "compose", "-f", "compose.yaml"]
    run("compose-config", compose + ["config", "--quiet"])
    run("code-manifest", compose + ["run", "--rm", "--no-deps", "reviewer", "check"])
    run("release-plan", compose + ["run", "--rm", "--no-deps", "reviewer", "plan"])
    run("claim-inventory", compose + ["run", "--rm", "--no-deps", "reviewer", "claims", "--inventory"])
    coverage = json.loads((root / "results/release-checks/claim-coverage.json").read_text())
    if coverage["manuscript_problems"]:
        raise ValueError("Incomplete manuscript mapping: " + repr(coverage["manuscript_problems"]))
    run("claim-command-coverage", compose + ["run", "--rm", "--no-deps", "reviewer", "claims"])
    run("scientific-dispatch-preflight", compose + ["run", "--rm", "--no-deps", "reviewer", "preflight", "all"])
    for name in ("prepare", "exomiser", "lirical", "phrank", "phen2disease", "reassessment-exomiser", "reassessment-lirical", "reassessment-phen2disease", "reassessment-phen2gene", "source-proof", "components-exomiser", "components-lirical", "source-trace-exomiser", "source-trace-lirical"):
        run(name + "-help", compose + ["run", "--rm", "--no-deps", name, "--help"])
    run("release-tests", compose + ["run", "--rm", "--no-deps", "--entrypoint", "python", "reviewer",
                                    "-B", "-m", "unittest", "discover", "-s", "/opt/release", "-p", "test_release.py", "-v"])
    run("workflow-tests",compose+["run","--rm","--no-deps","--entrypoint","python","reviewer",
        "-B","-m","unittest","discover","-s","/opt/release","-p","test_workflow.py","-v"])
    # A disposable writable container reproduces a root-created lock without
    # mounting any project data. Compose deliberately makes the reviewer root
    # filesystem read-only, so this ownership test must use plain docker run.
    reviewer_image = json.loads((root / "compose.yaml").read_text())["services"]["reviewer"]["image"]
    run("acquisition-ownership-tests",["docker","run","--rm","--network","none",
        "--entrypoint","python",reviewer_image,"-B","-m","unittest","discover",
        "-s","/opt/release","-p","test_acquisition_entry.py","-v"])
    run("source-proof-tests", compose + ["run", "--rm", "--no-deps", "--entrypoint", "python", "source-proof",
                                         "-B", "-m", "unittest", "discover", "-s", "/opt/audit/tests", "-v"])
    for suite in ("fresh_analysis", "fresh_supplement", "fresh_established", "fresh_reassessments", "fresh_conversions", "fresh_nf1", "fresh_displays", "fresh_review", "claim_coverage", "temporal_policy"):
        run(suite + "-tests", compose + ["run", "--rm", "--no-deps", "--entrypoint", "python", "analysis",
            "-B", "-m", "unittest", "discover", "-s", "/repository/code/reconstruction_tests", "-p", "test_" + suite + ".py", "-v"])
    for service,suites in [("prepare",("metadata_clock","date_acquisition","range_transport","authored_inputs")),
                           ("reassessment-exomiser",("parallel_acquisition","phenotype_model_readers")),
                           ("exomiser",("fresh_integration_sample","native_source_evidence","variant_audit","native_audit_parity","phenotype_model_readers")),
                           ("lirical",("variant_audit","native_audit_parity")),
                           ("components-exomiser",("exomiser_components",)),
                           ("components-lirical",("lirical_components",)),
                           ("source-proof",("proof_profiles","proof_verify"))]:
        for suite in suites:
            run(service+'-'+suite+'-tests',compose+["run","--rm","--no-deps","-v","./code:/repository/code:ro",
                "-e","PYTHONPATH=/app:/repository/code",
                "--entrypoint","python3",service,"-B","-m","unittest","discover",
                "-s","/repository/code/reconstruction_tests","-p","test_"+suite+".py","-v"])
    # Unit tests use synthetic rows. This step fetches every pinned annotation
    # source by its pin and reads it with the component stage's own reader, so
    # a provider layout that reader cannot read stops acceptance, not the run.
    run('components-exomiser-source-pins',compose+["run","--rm","--no-deps","--entrypoint","python3","components-exomiser",
        "-B","/release/acquisition_entry.py","--write-root","/proof-work","--",
        "python3","-B","/release/check_source_pins.py"])
    run('native-batch-parallel-tests',compose+["run","--rm","--no-deps","--entrypoint","python3","exomiser",
        "-B","-m","unittest","exomiser.measurement.test_parallel","-v"])
    run('exomiser-runner-regressions',compose+["run","--rm","--no-deps","--entrypoint","python3","exomiser",
        "-B","-m","unittest","discover","-s","/app/exomiser/measurement","-t","/app","-v"])
    run('lirical-runner-regressions',compose+["run","--rm","--no-deps","--entrypoint","python3","lirical",
        "-B","-m","unittest","discover","-s","/app/lirical","-t","/app","-v"])
    for name in ("prepare", "exomiser", "lirical", "phrank", "phen2disease"):
        run(name + "-signed-input-tests", compose + ["run", "--rm", "--no-deps", "--entrypoint", "python3", name,
                                                    "-B", "-m", "unittest", "patients.test_phenotypes", "-v"])
    services = json.loads((root / "compose.yaml").read_text())["services"]
    images = {}
    source_inventory = json.loads((root / "code/release_tools/copied-source-inventory.json").read_text())
    # Author-produced inputs are the only data files an image may carry.
    authored = json.loads((root / "code/release_tools/authored-inputs.json").read_text(encoding="utf-8"))["files"]
    for name, service in services.items():
        image = json.loads(run(name + "-image", ["docker", "image", "inspect", service["image"]]))[0]
        images[name] = {"tag": service["image"], "id": image["Id"], "bytes": image["Size"]}
        if name in ("reviewer", "analysis", "source-proof"):
            continue
        script = "import hashlib,json;from pathlib import Path;p=Path('/app');print(json.dumps({str(x.relative_to(p)):hashlib.sha256(x.read_bytes()).hexdigest() for x in p.rglob('*') if x.is_file() and '__pycache__' not in x.parts}))"
        files = json.loads(run(name + "-source-hashes", ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python3", service["image"], "-B", "-c", script]))
        matched = 0
        for rel, checksum in files.items():
            key = "code/" + rel
            if key in source_inventory:
                if source_inventory[key]["sha256"] != checksum:
                    raise ValueError("Image source differs: " + name + ":" + rel)
                matched += 1
            elif rel != "requirements.txt":
                raise ValueError("Unlisted application file: " + name + ":" + rel)
            if key in authored:
                if authored[key]["sha256"] != checksum:
                    raise ValueError("Authored input differs in image: " + name + ":" + rel)
            elif any(rel.endswith(ext) for ext in (".gz", ".zip", ".sqlite", ".vcf", ".pdf", ".tsv")):
                raise ValueError("Scientific payload in runtime image: " + rel)
        if matched == 0:
            raise ValueError("Vacuous image/source check")
        images[name]["source_files_verified"] = matched
    project = Path(__file__).resolve().parents[2]
    protected = json.loads((project / "reproduction/source-audit/protected-before.json").read_text())
    differences = [name for name, expected in protected.items() if not (project/name).is_file() or sha(project/name) != expected]
    if differences:
        raise ValueError("Protected active source changed: " + repr(differences))
    report = {"checked_utc": datetime.now(timezone.utc).isoformat(), "status": "passed",
              "candidate": str(root), "candidate_manifest_sha256": sha(root / "code-manifest.json"),
              "commands": records, "images": images,
              "protected_active_source_files_unchanged": len(protected),
              "scientific_data_in_candidate": sorted(authored), "author_data_download_added": False,
              "full_clean_reconstruction_verified": False,
              "scope": "Local source-only build and interface/regression checks. Full clean-server scientific execution is still required."}
    (output / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Acceptance passed; complete scientific rerun remains unexecuted.", flush=True)


if __name__ == "__main__":
    main()
