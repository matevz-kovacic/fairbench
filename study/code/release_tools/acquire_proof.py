"""Acquire original HPO release assets for the non-interventional source audit."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, "/app")
from common import http, parallel_acquisition


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("/proof-inputs"))
    args = parser.parse_args(argv)
    pins = json.loads(Path(__file__).with_name("proof-upstream.json").read_text())
    folder = args.output/"hpo"
    folder.mkdir(parents=True, exist_ok=True)

    def acquire(item):
        name, pin = item
        path = http.download_file(pin["url"], folder/name, expected_sha256=pin["sha256"])
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if checksum != pin["sha256"]:
            raise ValueError("Proof source changed: " + name)
        return name, dict(url=pin["url"], sha256=checksum, bytes=path.stat().st_size)

    files = dict(parallel_acquisition.ordered(acquire, list(pins["files"].items())))
    (args.output/"acquisition.json").write_text(json.dumps(dict(schema=1,
        source="Original upstream public HPO release assets", files=files), indent=2)+"\n", encoding="utf-8")
    print(json.dumps(dict(status="passed", upstream_files=len(files), directory=str(folder))))


if __name__ == "__main__":
    main()
