"""Audit manuscript-to-command coverage without treating saved results as a run.

The inventory binds to the actual TeX bytes. A changed manuscript invalidates
the review rather than silently inheriting an old 'covered' label. Numerical
claims and their validators are separate from normative statements and cited
literature, which cannot be established by rerunning this study.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def uncomment(text):
    return re.sub(r"(?<!\\)%[^\n]*", "", text)


def document_inventory(path):
    raw = path.read_text(encoding="utf-8")
    text = uncomment(raw)
    labels = re.findall(r"\\label\{([^}]+)\}", text)
    inputs = [p for p in re.findall(r"\\(?:input|manuscripttable)\{([^}]+)\}", text)
              if not re.fullmatch(r"#[1-9]", p)]  # A macro argument is not an input file.
    figures = re.findall(r"\\includegraphics(?:\[[^]]*\])?\s*\{([^}]+)\}", text)
    headings = [re.sub(r"\s+", " ", h) for h in re.findall(
        r"\\(?:sub)?section\*?\{([^}]+)\}", text)]
    return dict(sha256=digest(path), labels=labels, inputs=inputs,
                figures=figures, headings=headings)


def inspect(root, specification):
    root = Path(root).resolve()
    spec = json.loads(Path(specification).read_text(encoding="utf-8"))
    problems, documents = [], {}
    for name, record in spec["documents"].items():
        path = root / record["path"]
        if not path.is_file():
            problems.append("Missing manuscript source: " + record["path"])
            continue
        current = document_inventory(path)
        documents[name] = current
        if current != record["inventory"]:
            problems.append("Manuscript changed; review claim mapping again: " + name)

    commands = spec["commands"]
    groups, used_labels, used_assets = [], set(), set()
    ids = [c["id"] for c in spec["claims"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate claim identifier")
    for claim in spec["claims"]:
        missing = []
        for item in claim.get("labels", []):
            doc, label = item.split(":", 1)
            used_labels.add((doc, label))
            if label not in documents.get(doc, {}).get("labels", []):
                missing.append("Missing claim label: " + item)
        for item in claim.get("assets", []):
            doc, asset = item.split(":", 1)
            used_assets.add((doc, asset))
            current = documents.get(doc, {})
            if asset not in current.get("inputs", []) + current.get("figures", []):
                missing.append("Missing claim asset: " + item)
        for command in claim.get("commands", []):
            if command not in commands:
                missing.append("Unknown command: " + command)
                continue
            entry = commands[command]
            if entry["fresh_dispatch"] != "tested":
                missing.append(command + ": " + entry["fresh_dispatch"])
            for source in entry["implementation"]:
                if not (root / source).is_file():
                    missing.append("Implementation missing: " + source)
        empirical = claim["kind"] == "empirical"
        if empirical and not claim.get("commands"):
            missing.append("No producer/verification command")
        if empirical and not claim.get("verification"):
            missing.append("No claim-specific acceptance rule")
        groups.append(dict(**claim, command_coverage=(
            "not_applicable" if not empirical else "gap" if missing else "wired_and_tested"),
            gaps=missing))
    for doc, current in documents.items():
        for label in current["labels"]:
            if (doc, label) not in used_labels:
                problems.append("Unmapped labelled item: " + doc + ":" + label)
        for asset in current["inputs"] + current["figures"]:
            if (doc, asset) not in used_assets:
                problems.append("Unmapped display/input: " + doc + ":" + asset)
    gaps = sum(g["command_coverage"] == "gap" for g in groups)
    return dict(schema=1, status="passed" if not problems and not gaps else "incomplete",
                scope="Fresh-code command coverage; not a scientific result verification",
                manuscript_problems=problems, empirical_groups=sum(g["kind"] == "empirical" for g in groups),
                groups_with_command_gaps=gaps, commands=commands, claims=groups)


def render(report):
    lines = ["# Manuscript and supplement command coverage", "",
             "Status: **" + report["status"] + "**. Package checks, saved-evidence checks and fresh scientific reconstruction are distinct.", "",
             "| Claim group | Commands | Fresh execution coverage |",
             "|---|---|---|"]
    for row in report["claims"]:
        lines.append("| " + row["id"] + ": " + row["summary"] + " | " +
                     "; ".join("`" + report["commands"][c]["shell"] + "`" for c in row.get("commands", [])) +
                     " | " + row["command_coverage"] + " |")
    for row in report["claims"]:
        if row["gaps"]:
            lines += ["", "**" + row["id"] + "**", ""] + ["- " + p for p in row["gaps"]]
    if report["manuscript_problems"]:
        lines += ["", "Document mapping errors:", ""] + ["- " + p for p in report["manuscript_problems"]]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/repository"))
    parser.add_argument("--specification", type=Path)
    parser.add_argument("--output", type=Path, default=Path("/output"))
    parser.add_argument("--inventory", action="store_true",
                        help="Write the inventory even if coverage is incomplete; do not certify readiness")
    args = parser.parse_args(argv)
    spec = args.specification or args.root / "code/release_tools/manuscript-claims.json"
    report = inspect(args.root, spec)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "claim-coverage.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    (args.output / "claim-coverage.md").write_text(render(report), encoding="utf-8", newline="\n")
    print(json.dumps({k: report[k] for k in ("status", "empirical_groups", "groups_with_command_gaps", "manuscript_problems")}, indent=2))
    return 0 if args.inventory or report["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
