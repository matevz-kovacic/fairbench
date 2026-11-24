"""Read-only upstream probe: compare identity without retaining a data payload.

The result does not certify historical availability or authorize substitution.
No downloaded response is installed into any study tree or Docker image.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    url = "https://search.thegencc.org/download/action/submissions-export-tsv"
    expected = "90b7d1ae77112b020a3254291685de0b8c25d1d6dc8eb6602cde420d5e25105d"
    result = {"url": url, "expected_sha256": expected, "checked_utc": datetime.now(timezone.utc).isoformat(), "payload_retained": False}
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Fairbench-reconstruction-check/1.0"})
        with urllib.request.urlopen(request, timeout=45) as response:
            result.update(final_url=response.url, http_status=response.status,
                          content_type=response.headers.get("Content-Type"),
                          last_modified=response.headers.get("Last-Modified"), etag=response.headers.get("ETag"))
            h = hashlib.sha256()
            size = 0
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > 256 * 1024 * 1024:
                    raise ValueError("Probe exceeded 256 MiB bound")
                h.update(chunk)
            result.update(bytes=size, sha256=h.hexdigest(), exact_frozen_identity=h.hexdigest() == expected)
    except Exception as error:
        result.update(status="unresolved", error_type=type(error).__name__, error=str(error))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
