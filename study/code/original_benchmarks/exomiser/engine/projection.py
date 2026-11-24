"""
Unit: original_benchmarks.exomiser.engine.projection
Layer: Adapter
Purpose: Read native JSON incrementally and retain only comparison inputs.
Contract: Preserve every scored gene and its original double precision score.
          Hash every native byte, including annotations that are not retained.
"""

import hashlib
import re

import ijson

from common import files


def native_digest(document):
    """Return only the captured raw JSON digest; a compact-file hash is not equivalent."""
    receipt = document.get("native_output") if isinstance(document, dict) else None
    digest = receipt.get("sha256") if isinstance(receipt, dict) else None

    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("Native output is missing a valid raw-output SHA-256 capture receipt")

    return digest


class HashedReader:
    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()
        self.bytes = 0

    def read(self, size=-1):
        block = self.source.read(size)
        self.digest.update(block)
        self.bytes += len(block)

        return block


def project(source, destination):
    reader = HashedReader(source)
    events = ijson.parse(reader, use_float=True)

    if next(events, None) != ("", "start_array", None):
        raise ValueError("Native Exomiser output must be a JSON gene array")

    genes = []
    total = 0

    for gene in ijson.items(events, "item"):
        total += 1

        if not isinstance(gene, dict):
            raise ValueError("Native Exomiser gene must be an object")

        if "combinedScore" not in gene:
            continue

        genes.append({"geneIdentifier": {"geneId": gene["geneIdentifier"]["geneId"]},
                      "geneSymbol": gene["geneSymbol"], "combinedScore": gene["combinedScore"]})

    receipt = {"sha256": reader.digest.hexdigest(), "bytes": reader.bytes, "gene_records": total}
    files.write_json(destination, {"genes": genes, "native_output": receipt})

    return receipt
