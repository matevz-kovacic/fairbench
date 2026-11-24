"""An execution guard, not a replacement ranker or a way to reuse old results."""
import json
import os
from pathlib import Path
import sys

from control import preflight


def main():
    service, *arguments = sys.argv[1:]
    # Native help must remain inspectable without downloads or ready markers.
    if not any(a in ("--help", "-h") for a in arguments):
        status = json.loads(Path(__file__).with_name("release-status.json").read_text())
        code = preflight(status, service)
        if code:
            return code
    system = service.removeprefix("reassessment-")
    if not any(a in ("--help", "-h") for a in arguments):
        control = Path(os.environ["FAIRBENCH_DOWNLOAD_CONTROL"])
        control.mkdir(parents=True, exist_ok=True)
        # Compose creates bind directories as root; native launchers drop to
        # UID 1000. Change this dedicated empty-control owner, not data trees.
        if os.geteuid() == 0:
            os.chown(control, 1000, 1000)
    os.execv(sys.executable, [sys.executable, "-B", "-m", "container_storage", system, *arguments])


if __name__ == "__main__":
    sys.exit(main())
