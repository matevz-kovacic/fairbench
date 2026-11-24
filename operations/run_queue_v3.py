"""Host-only scheduling of the unchanged public commands for one run directory.

No scientific computation lives here. Each job is the command named in the
plan, started once as its own transient systemd unit that writes a durable exit
receipt. A failed or unreceipted job stays failed and blocks its dependants;
nothing is retried or restarted. The monitor may be restarted at any time: it
re-reads receipts and unit states, never a job's memory.
"""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import time


WRAPPER = ('log="$1"; receipt="$2"; shift 2; set +e; "$@" >> "$log" 2>&1; code=$?; '
           'printf "%s\\n" "$code" > "$receipt.tmp"; mv "$receipt.tmp" "$receipt"; exit "$code"')
TERMINAL = ("complete", "failed", "blocked")


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    temporary = Path(str(path) + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def exit_code(receipt):
    """A receipt is written by the job's own shell after the command returns."""
    try:
        return int(Path(receipt).read_text(encoding="utf-8").strip())

    except FileNotFoundError:
        return None


def unit_alive(unit):
    result = subprocess.run(["systemctl", "show", unit, "-p", "ActiveState", "--value"],
                            capture_output=True, text=True, check=True)

    return result.stdout.strip() in ("active", "activating", "deactivating")


def identity(root, operations, plan_path):
    """Refuse to schedule anything but the accepted, frozen candidate."""
    manifest = sha(root / "code-manifest.json")
    acceptance = json.loads((operations / "acceptance.json").read_text(encoding="utf-8"))

    if acceptance["status"] != "passed" or acceptance["candidate_manifest_sha256"] != manifest:
        raise ValueError("The candidate in this directory is not the accepted one")

    freeze = json.loads((root / "results/release-checks/rerun-freeze.json").read_text(encoding="utf-8"))

    if freeze["identity"]["source_manifest_sha256"] != manifest:
        raise ValueError("The frozen plan belongs to another candidate")

    return {"source_manifest_sha256": manifest, "plan_sha256": sha(plan_path), "scheduler_sha256": sha(__file__)}


def observe(record):
    """Receipt first, then the unit, then the receipt again to close the race."""
    code = exit_code(record["receipt"])

    if code is None and unit_alive(record["unit"]):
        return "running", None

    if code is None:
        code = exit_code(record["receipt"])

    if code is None:
        return "failed", None

    return ("complete" if code == 0 else "failed"), code


def launch(name, record, root, operations, prefix):
    unit = prefix + "-" + name
    record.update(unit=unit, log=str(operations / (name + ".log")), receipt=str(operations / (name + ".exit")),
                  started_utc=now())
    environment = record.get("environment", {"FAIRBENCH_CPUS": str(record["cpus"]),
                                             "FAIRBENCH_MEMORY": str(record["memory_gib"]) + "g"})
    command = ["systemd-run", "--quiet", "--unit=" + unit, "--working-directory=" + str(root),
               *("--setenv=" + key + "=" + value for key, value in sorted(environment.items())),
               "bash", "-c", WRAPPER, "bash", record["log"], record["receipt"], *record["command"]]

    return subprocess.run(command, capture_output=True, text=True)


def ready(record, state, advance_on_failure):
    statuses = [state["jobs"][name]["status"] for name in record["deps"]]

    if advance_on_failure:
        return "start" if all(status in ("complete", "failed") for status in statuses) else "wait"

    if any(status in ("failed", "blocked") for status in statuses):
        return "block"

    return "start" if all(status == "complete" for status in statuses) else "wait"


def monitor(root, operations, plan_path, prefix):
    lock = (operations / "queue.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    current = identity(root, operations, plan_path)
    status_path = operations / "queue-status.json"

    if status_path.exists():
        state = json.loads(status_path.read_text(encoding="utf-8"))

        if state["identity"] != current:
            raise ValueError("This directory was scheduled with another candidate, plan or scheduler")

    else:
        state = {"schema": 3, "identity": current, "started_utc": now(), "status": "running",
                 "budget": plan["budget"], "advance_on_failure": plan.get("advance_on_failure", False),
                 "jobs": {name: dict(job, status="pending") for name, job in plan["jobs"].items()}}

    while True:
        for name, record in state["jobs"].items():
            if record["status"] == "starting":
                # The monitor stopped between saving its intent and the launch
                # result. Never start a job twice: read what actually happened.
                record["status"] = "running"

            if record["status"] != "running":
                continue

            status, code = observe(record)

            if status != "running":
                record.update(status=status, exit_code=code, ended_utc=now())
                print(now(), name, status, "exit", code, flush=True)

        cpus = sum(record["cpus"] for record in state["jobs"].values() if record["status"] == "running")
        memory = sum(record["memory_gib"] for record in state["jobs"].values() if record["status"] == "running")

        for name, record in state["jobs"].items():
            if record["status"] != "pending":
                continue

            decision = ready(record, state, state["advance_on_failure"])

            if decision == "block":
                record["status"] = "blocked"
                print(now(), name, "blocked", flush=True)
                continue

            if (decision == "wait" or cpus + record["cpus"] > state["budget"]["cpus"]
                    or memory + record["memory_gib"] > state["budget"]["memory_gib"]):
                continue

            record["status"] = "starting"
            save(status_path, state)
            result = launch(name, record, root, operations, prefix)

            if result.returncode:
                record.update(status="failed", launch_error=result.stderr.strip(), ended_utc=now())
                print(now(), name, "could not be started:", result.stderr.strip(), flush=True)
                continue

            record["status"] = "running"
            cpus += record["cpus"]
            memory += record["memory_gib"]
            print(now(), name, "started", flush=True)

        finished = all(record["status"] in TERMINAL for record in state["jobs"].values())
        succeeded = all(record["status"] == "complete" for record in state["jobs"].values())
        state.update(updated_utc=now(), admitted_cpus=cpus, admitted_memory_gib=memory,
                     status=("complete" if succeeded else "failed") if finished else "running")
        save(status_path, state)

        if finished:
            # The outcome is the saved status. A nonzero exit would make the
            # service manager restart a monitor that has nothing left to do.
            print(now(), "queue finished:", state["status"], flush=True)

            return 0

        time.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--operations", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--unit-prefix", required=True)
    arguments = parser.parse_args()

    return monitor(arguments.root.resolve(), arguments.operations.resolve(), arguments.plan.resolve(),
                   arguments.unit_prefix)


if __name__ == "__main__":
    raise SystemExit(main())
