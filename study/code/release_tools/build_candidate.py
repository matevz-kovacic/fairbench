"""Export a code-only build candidate without modifying accepted run sources.

The D-wave files are copied byte-for-byte from their reviewed inventory. Real
evidence is deliberately NOT copied, embedded, or supplied via an author-data
download. Missing reconstruction steps remain explicit release gates.
The only exception is the list in authored-inputs.json: inputs the authors
produced by hand, which no provider distributes and no code can regenerate.
"""
from __future__ import annotations

import argparse
import copy as copying
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "reproduction/d-wave"
SUFFIXES = {".py", ".java", ".yaml", ".yml", ".json", ".toml", ".txt", ".sh"}
SYSTEMS = ("exomiser", "lirical", "phrank", "phen2disease")
ORIGINAL = ("exomiser", "lirical", "phen2disease", "phen2gene")
TAG = "code-only-20261116-r13"
AUTHORED = ROOT / "code/release_tools/authored-inputs.json"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def compose():
    services = {}
    for name in ("prepare", *SYSTEMS, *("reassessment-" + s for s in ORIGINAL)):
        original = name.startswith("reassessment-")
        system = name.removeprefix("reassessment-")
        folder = "common/data" if name == "prepare" else ("original_benchmarks/" + system if original else system)
        service = {
            "platform": "linux/amd64", "init": True,
            "build": {"context": "./code", "dockerfile": folder + "/Dockerfile"},
            "image": "fairbench-release-" + name + ":" + TAG,
            "cpus": "${FAIRBENCH_CPUS:-24}", "mem_limit": "${FAIRBENCH_MEMORY:-384g}",
            "stop_grace_period": "2m",
            "environment": {
                "FAIRBENCH_PARALLEL_DOWNLOADS": "1",
                "FAIRBENCH_DOWNLOAD_FILES": "${FAIRBENCH_DOWNLOAD_FILES:-4}",
                "FAIRBENCH_DOWNLOADS_PER_HOST": "${FAIRBENCH_DOWNLOADS_PER_HOST:-2}",
                "FAIRBENCH_DOWNLOAD_RANGES": "${FAIRBENCH_DOWNLOAD_RANGES:-4}",
                "FAIRBENCH_DOWNLOAD_RESERVE_BYTES": "${FAIRBENCH_DOWNLOAD_RESERVE_BYTES:-21474836480}",
                "FAIRBENCH_DOWNLOAD_CONTROL": "/download-control",
            },
            # Keep the native launchers intact. This outer guard prevents an
            # old scientific profile being advertised as the corrected rerun.
            "entrypoint": ["python3", "-B", "/release/gate.py", name],
            "volumes": [
                "./code/release_tools:/release:ro",
                "./code:/host/project:ro",
                "./data/control/downloads:/download-control",
                "./data/control/" + ("reassessments" if original else "main") + ":/storage",
            ],
        }
        if original:
            service["volumes"] += [
                f"./data/reassessments/{system}:/app/data/original_benchmarks/{system}",
                f"./results/native/reassessments/{system}:/app/results/original_benchmarks/{system}",
                f"./results/exports/reassessments/{system}:/host/results/{system}",
            ]
        else:
            service["volumes"].append("./data/patients:/app/data/patients" + ("" if name == "prepare" else ":ro"))
            if name != "prepare":
                service["volumes"] += [
                    f"./data/{system}:/app/data/{system}",
                    f"./results/native/main/{system}:/app/results/{system}",
                    f"./results/exports/main/{system}:/host/results/{system}",
                ]
        if name in ('phrank', 'phen2disease', 'reassessment-exomiser'):
            service['command'] = ['--deep-inspection']
        # There is intentionally no /host/data mount and no old result mount.
        services[name] = service
    for name, dockerfile in (("reviewer", "release_tools/Dockerfile"), ("analysis", "release_tools/analysis.Dockerfile")):
        services[name] = {
            "platform": "linux/amd64", "build": {"context": "./code", "dockerfile": dockerfile},
            "image": "fairbench-release-" + name + ":" + TAG,
            "network_mode": "none", "read_only": True, "tmpfs": ["/tmp"],
            "volumes": [".:/repository:ro", "./results/release-checks:/output"],
            "command": ["plan"] if name == "reviewer" else ["preflight", "analysis"],
        }
    services["source-proof"] = {
        "platform": "linux/amd64", "build": {"context": "./code", "dockerfile": "source_proof/Dockerfile"},
        "image": "fairbench-release-source-proof:" + TAG,
        "network_mode": "none", "read_only": True, "tmpfs": ["/tmp"],
        "command": ["--help"],
        "volumes": ["./results/native/main:/runs:ro", "./data/source-proof:/proof-inputs:ro",
                    "./results/source-traces:/traces:ro", "./results/source-components:/components:ro",
                    "./results/source-proof:/output"],
    }
    # Acquisition uses the tested common HTTP owner; no patient preparation or
    # metadata bundle is needed to fetch these original upstream source files.
    services["proof-acquire"] = {
        "platform": "linux/amd64", "image": services["prepare"]["image"],
        # One builder owns each image tag. Repeating the prepare build on its
        # aliases races image export in Docker's containerd image store.
        "init": True,
        "entrypoint": ["python3", "-B", "/release/acquire_proof.py"],
        "environment": services["prepare"]["environment"].copy(),
        "volumes": ["./code/release_tools:/release:ro", "./data/source-proof:/proof-inputs",
                    "./data/control/downloads:/download-control"],
    }
    services['date-evidence'] = copying.deepcopy(services['proof-acquire'])
    services['date-evidence']['entrypoint'] = ['python3','-B','/release/acquire_dates.py']
    services['date-evidence']['volumes'] = ['./code/release_tools:/release:ro',
        './data/date-evidence:/date-evidence','./data/control/downloads:/download-control']
    for system in ("exomiser", "lirical"):
        # Reuse the native image and storage owner, but the accepted capture
        # entry point requires explicit selections and a code-hashed result
        # namespace. These services never rewrite or append to the main run.
        service = copying.deepcopy(services[system])
        service.pop("build")
        service["profiles"] = ["trace"]
        service["entrypoint"] = ["python3", "-B", "/audit/capture_entry.py", system]
        service["volumes"] += ["./code/source_proof:/audit:ro", "./results/source-traces:/traces"]
        services["source-trace-" + system] = service
    for system in ("exomiser", "lirical"):
      services["components-"+system] = {
        "platform": "linux/amd64", "init": True,
        "build": {"context":"./code", "dockerfile":"release_tools/components.Dockerfile",
                  "args":{"SYSTEM":system},
                  "additional_contexts":{"native_base":"service:"+system}},
        "image":"fairbench-release-components-"+system+":" + TAG,
        "entrypoint":["python3","-B","/opt/analysis/"+system+"_components.py"],
        "environment":services["prepare"]["environment"].copy(),
        "volumes":["./results/native/main:/runs:ro", "./data/source-components/"+system+":/proof-work",
                   "./results/source-components:/output", "./data/control/downloads:/download-control"],
    }
    for name,roots in (('proof-acquire',['/proof-inputs']),('date-evidence',['/date-evidence']),
                       ('components-exomiser',['/proof-work','/output']),('components-lirical',['/proof-work','/output'])):
        service=services[name]
        prefix=['python3','-B','/release/acquisition_entry.py']
        for root in roots:prefix+=['--write-root',root]
        service['entrypoint']=prefix+['--']+service['entrypoint']
        if './code/release_tools:/release:ro' not in service['volumes']:
            service['volumes'].append('./code/release_tools:/release:ro')
    return {"name": "fairbench-code-only-20261116", "services": services}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT / "results/release-preparation-20261116/github")
    parser.add_argument("--paper", type=Path, default=ROOT,
                        help="Tree holding paper/build/manuscript.tex and paper/results-work/supplementary.tex. "
                             "Defaults to the working manuscript. Name an earlier candidate to keep the "
                             "claim-to-command audit bound to the sources it was written against.")
    args = parser.parse_args()
    paper = args.paper.resolve()
    dest = args.destination.resolve()
    permitted = (ROOT / "results/release-preparation-20261116").resolve()
    if not dest.is_relative_to(permitted) or dest == permitted:
        raise ValueError("Candidate must be a child of the designated preparation directory")
    if dest.exists():
        raise ValueError("Use an empty destination; never overwrite an existing release")
    before = json.loads((ROOT / "reproduction/d-wave-evidence/source-manifest.json").read_text())
    copied = {}

    def copy(source, relative, *, reviewed=False):
        source = Path(source)
        if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
            raise ValueError("Source outside the authorized project")
        checksum = digest(source)
        if reviewed:
            key = source.relative_to(BASE).as_posix()
            if before.get(key, {}).get("sha256") != checksum:
                raise ValueError("Reviewed source identity differs: " + key)
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if digest(target) != checksum:
            raise ValueError("Copy changed bytes")
        copied[relative] = {"sha256": checksum, "bytes": target.stat().st_size,
                            "source": source.relative_to(ROOT).as_posix(), "reviewed_d_wave": reviewed}

    for folder in ("common", "patients", "measurements", "container_storage", *SYSTEMS, *("original_benchmarks/" + s for s in ORIGINAL)):
        for path in sorted((BASE / folder).rglob("*")):
            rel = path.relative_to(BASE)
            if not path.is_file() or set(rel.parts) & {"__pycache__", ".pytest_cache", "review", "evidence", "fixtures"}:
                continue
            if path.suffix in SUFFIXES or path.name == "Dockerfile":
                copy(path, "code/" + rel.as_posix(), reviewed=True)
    for path in sorted((BASE / "original_benchmarks").glob("*.py")):
        copy(path, "code/" + path.relative_to(BASE).as_posix(), reviewed=True)
    for name in ("configs/manifest.yaml", "original_benchmarks/compose.yaml", "pyproject.toml",
                 "scripts/verify_signed_phenotypes.py", *("run_" + s + ".py" for s in SYSTEMS),
                 *("scripts/run_" + s + "_study.py" for s in SYSTEMS)):
        copy(BASE / name, "code/" + name, reviewed=True)

    # Evidence folders stay excluded. Copy only the named author-produced
    # inputs, each at its approved identity, into a folder of their own.
    authored = json.loads(AUTHORED.read_text(encoding="utf-8"))["files"]
    for relative, record in authored.items():
        source = ROOT / record["source"]
        if digest(source) != record["sha256"] or source.stat().st_size != record["bytes"]:
            raise ValueError("Authored input differs from its approved identity: " + relative)
        copy(source, relative, reviewed=True)

    audit = ROOT / "reproduction/source-audit/fairbench-source-evidence-20261114-r1/audit"
    for folder in ("source_audit", "tests"):
        for path in sorted((audit / folder).rglob("*.py")):
            if "__pycache__" not in path.parts:
                copy(path, "code/source_proof/" + path.relative_to(audit).as_posix())
    for name in ("capture_entry.py", "capture_run.py"):
        copy(audit / name, "code/source_proof/" + name)

    # Retain current analysis IMPLEMENTATIONS, never their measurements or
    # old acquisition receipts. Porting their inputs is explicitly unfinished.
    # The closure run's date_overlay.py is not carried: this release applies
    # date decisions in patients/temporal_policy.py, which changes publication
    # records only and leaves every discovery assessment as it was computed.
    closure = ROOT / "data/reviewer-followup/submission-closure-20261115"
    for name in ("build_corrected_analysis.py", "complete_corrected_tables.py",
                 "verify_exomiser_native_witness.py", "verify_lirical_native_witnesses.py"):
        copy(closure / name, "code/analysis/closure/" + name)
    for name in ("analyze.py", "tables.py", "figures.py", "requirements.txt"):
        copy(ROOT / "paper/results-work" / name, "code/analysis/paper/" + name)
    copy(ROOT / "code/reconstruction/fresh_analysis.py", "code/analysis/fresh_analysis.py")
    copy(ROOT / "code/reconstruction/proof_profiles.py", "code/source_proof/proof_profiles.py")
    copy(ROOT / "code/reconstruction/proof_verify.py", "code/source_proof/proof_verify.py")
    for name in ("proof_stats.py", "fresh_supplement.py", "fresh_reassessments.py", "fresh_conversions.py",
                 "fresh_displays.py", "fresh_established.py", "fresh_nf1.py", "fresh_review.py", "lirical_components.py", "exomiser_components.py", "exomiser-source-pins.json"):
        copy(ROOT/"code/reconstruction"/name,"code/analysis/"+name)
    # Only scientific readers, accounting, checks and Java components. Remote
    # operations, SSH helpers and machine-specific launchers are not released.
    audit_folder = closure / "cohort-source-analysis"
    selected = {"hpo_source_reader.py", "verification_output.py", "clinvar_evidence.py", "replay_readonly.py",
                "lirical_cohort.py", "lirical_all_snapshots.py", "lirical_adjacent_releases.py",
                "exomiser_phenotype_cohort.py", "exomiser_all_snapshots.py", "exomiser_adjacent_releases.py",
                "clinvar_accounting.py", "account_exomiser_components.py", "snapshot_overview.py"}
    selected.update(p.name for p in audit_folder.glob("verify_*.py") if p.name not in {"verify_acquisition_resume.py", "verify_sealed_review.py"})
    selected.update(p.name for p in audit_folder.glob("test_*.py"))
    selected.update(p.name for p in audit_folder.glob("*.java"))
    for name in sorted(selected):
        copy(audit_folder / name, "code/analysis/cohort_source/" + name)
    for path in sorted((ROOT / "code/release_tools").iterdir()):
        if path.is_file() and (path.suffix in SUFFIXES or "Dockerfile" in path.name or path.name == "review.sh"):
            copy(path, "code/release_tools/" + path.name)
    # Transport changes are an explicit new-code overlay, never an in-place
    # edit of a frozen run. Inventory both the reviewed parent and replacement.
    replacements = {}
    for path in sorted((ROOT / "code/reconstruction/overlays").rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix not in SUFFIXES:
            continue
        relative = "code/" + path.relative_to(ROOT / "code/reconstruction/overlays").as_posix()
        parent = copied.get(relative)
        copy(path, relative)
        replacements[relative] = {"parent": parent, "replacement": copied[relative]}
    save(dest / "code/release_tools/acquisition-overlay.json", replacements)
    for path in sorted((ROOT / "code/reconstruction/tests").glob("*.py")):
        copy(path, "code/reconstruction_tests/" + path.name)
    copy(ROOT / "code/release_tools/source-proof.Dockerfile", "code/source_proof/Dockerfile")
    copy(ROOT / "docs/release-20261116/CAUSA-AGENT-HANDOFF.txt", "code/CAUSA-AGENT-HANDOFF.txt")
    copy(ROOT / "code/release_tools/README.txt", "README.md")
    (dest / "paper").mkdir(exist_ok=True)
    for name in ("paper/build/manuscript.tex", "paper/results-work/supplementary.tex"):
        copy(paper/name, name)
    bound = ("Current TeX sources are included to bind the claim-to-command audit to the actual manuscript."
             if paper == ROOT else
             "These TeX sources are the ones the claim-to-command audit was written against; they are byte-identical "
             "to the previous candidate's. The working manuscript has been revised since, and the audit is bound to "
             "the final text when the release package is assembled.")
    (dest / "paper/README.txt").write_text(bound + " Generated table/figure inputs and PDFs are not bundled; their production is audited separately.\n", encoding="utf-8")
    (dest / ".gitignore").write_text("/data/\n/results/\n.env\n.venv/\n**/__pycache__/\n**/.pytest_cache/\n*.pyc\n*.log\n", encoding="utf-8", newline="\n")
    (dest / ".gitattributes").write_text("* -text\n*.sh text eol=lf\n", encoding="utf-8", newline="\n")
    (dest / "code/.dockerignore").write_text("**/__pycache__/\n**/.pytest_cache/\n**/evidence/\n**/*.pyc\n**/*.gz\n**/*.zip\n**/*.pdf\n", encoding="utf-8", newline="\n")
    # JSON is a YAML subset, so Compose accepts this without a host YAML module.
    save(dest / "compose.yaml", compose())
    save(dest / "code/release_tools/copied-source-inventory.json", copied)
    inventory = {p.relative_to(dest).as_posix(): {"bytes": p.stat().st_size, "sha256": digest(p)}
                 for p in sorted(dest.rglob("*")) if p.is_file()}
    save(dest / "code-manifest.json", {"schema": 1, "scope": "code-only build candidate; not qualified for a complete fresh run", "files": inventory})
    archive = dest.parent / (dest.name + "-code-only.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        for p in sorted(dest.rglob("*")):
            if p.is_file():
                output.write(p, p.relative_to(dest).as_posix())
    archive.with_suffix(".zip.sha256").write_bytes((digest(archive) + "  " + archive.name + "\n").encode("ascii"))
    report = {"candidate": str(dest), "files": len(inventory) + 1,
              "source_bytes": sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()),
              "zip_bytes": archive.stat().st_size, "zip_sha256": digest(archive),
              "reviewed_files_copied_unchanged": sum(r["reviewed_d_wave"] for r in copied.values()),
              "scientific_data_packaged": sorted(authored), "author_data_download_dependency_added": False,
              "full_clean_reconstruction_verified": False}
    save(dest.parent / (dest.name + "-delivery.json"), report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
