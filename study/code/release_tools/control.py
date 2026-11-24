"""Inspect a code-only release and stop incomplete reconstructions explicitly."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_status(root):
    return json.loads((root / "code/release_tools/release-status.json").read_text(encoding="utf-8"))


def check(root):
    root = root.resolve()
    manifest = json.loads((root / "code-manifest.json").read_text(encoding="utf-8"))["files"]
    blocked = {".gz", ".zip", ".tar", ".sqlite", ".db", ".vcf", ".parquet", ".npy", ".npz", ".pt", ".pth", ".pkl", ".pdf"}
    actual = set()
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] in {"data", "results", ".git"} or set(rel.parts) & {"__pycache__", ".pytest_cache"}:
            continue
        if path.is_symlink():
            raise ValueError("Symlink in public source: " + rel.as_posix())
        if not path.is_file() or rel.as_posix() == "code-manifest.json":
            continue
        if path.suffix.lower() in blocked:
            raise ValueError("Scientific data/binary in code candidate: " + rel.as_posix())
        if path.stat().st_size >= 1024 * 1024:
            raise ValueError("Oversized source requires explicit review: " + rel.as_posix())
        actual.add(rel.as_posix())
    if actual != set(manifest):
        raise ValueError("Source coverage differs: missing=" + repr(sorted(set(manifest)-actual)) + "; unlisted=" + repr(sorted(actual-set(manifest))))
    for name, identity in manifest.items():
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or "\\" in name or ":" in name:
            raise ValueError("Unsafe manifest path")
        path = root / name
        if not path.resolve().is_relative_to(root) or path.stat().st_size != identity["bytes"] or sha(path) != identity["sha256"]:
            raise ValueError("Source identity differs: " + name)
    return {"status": "passed", "files": len(manifest), "source_bytes": sum(r["bytes"] for r in manifest.values()),
            "scope": "code-only package integrity; no scientific reconstruction performed"}


def preflight(status, stage):
    gates = [g for g in status["gates"] if stage in g["scope"] or stage == "all" and g["id"] != "publication-metadata"]
    if gates:
        for gate in gates:
            print(gate["id"] + ": " + gate["reason"], file=sys.stderr)
        return 2
    return 0


def freeze(root, output):
    check(root)
    identity = dict(source_manifest_sha256=sha(root/'code-manifest.json'),
                    plan_sha256=sha(root/'code/release_tools/rerun-plan.json'))
    output.mkdir(parents=True,exist_ok=True)
    path=output/'rerun-freeze.json'
    if path.exists():
        record=json.loads(path.read_text())
        if record['identity'] != identity:
            raise ValueError('Frozen rerun plan differs; use a separate run directory')
    else:
        record=dict(identity=identity,frozen_utc=datetime.now(timezone.utc).isoformat(),
                    status='frozen_before_native_rerun',
                    prior_exploratory_results_exist=True,independent_confirmatory_sample=False)
        path.write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8',newline='\n')
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "check", "preflight", "claims", "freeze"])
    parser.add_argument("stage", nargs="?", default="all")
    parser.add_argument("--root", type=Path, default=Path("/repository"))
    parser.add_argument("--output", type=Path, default=Path("/output"))
    parser.add_argument("--inventory", action="store_true")
    args = parser.parse_args(argv)
    if args.action == 'freeze':
        print(json.dumps(freeze(args.root,args.output),indent=2))
        return 0
    if args.action == "claims":
        from claim_coverage import main as claim_main
        forwarded = ["--root", str(args.root), "--output", str(args.output)]
        if args.inventory:
            forwarded.append("--inventory")
        return claim_main(forwarded)
    if args.action == "check":
        print(json.dumps(check(args.root), indent=2))
        return 0
    status = read_status(args.root)
    if args.action == "plan":
        print(json.dumps(status, indent=2))
        return 0
    return preflight(status, args.stage)


if __name__ == "__main__":
    sys.exit(main())
