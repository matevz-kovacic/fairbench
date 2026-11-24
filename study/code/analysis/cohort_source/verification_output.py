"""Redirect verification receipts without making scientific inputs writable."""
import json
import os
from pathlib import Path


def write_record(path, record):
    path=Path(path)
    destination=os.environ.get('FAIRBENCH_AUDIT_OUTPUT')
    if destination:
        # Only receipts move. Inputs are always read from their original paths;
        # a read-only Docker mount enforces that distinction during review.
        relative=path.resolve().relative_to(Path(__file__).resolve().parent)
        path=Path(destination).resolve()/relative
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
