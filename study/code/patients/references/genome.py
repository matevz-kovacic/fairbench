"""Stream a pinned FASTA and its byte-offset index into atomic completed files."""

import gzip
from pathlib import Path

from common import files


def prepare(archive, destination, fasta_sha256, index_sha256):
    destination = Path(destination)

    if not destination.exists():
        with files.atomic_file(destination) as temporary:
            with gzip.open(archive, "rb") as source, temporary.open("wb") as output:
                for block in iter(lambda: source.read(4 * 2**20), b""):
                    files.require_space(temporary, len(block))
                    output.write(block)

            _verify(temporary, fasta_sha256)

    else:
        _verify(destination, fasta_sha256)

    index = Path(str(destination) + ".fai")

    if not index.exists():
        with files.atomic_file(index) as temporary:
            build_index(destination, temporary)
            _verify(temporary, index_sha256)

    else:
        _verify(index, index_sha256)

    return destination, index


def build_index(source, destination):
    seen = set()
    name, length, offset, bases, width, short = None, 0, 0, 0, 0, False

    with Path(source).open("rb") as stream, Path(destination).open("w", encoding="ascii", newline="\n") as output:
        for line in stream:
            if line.startswith(b">"):
                if name is not None:
                    _row(output, name, length, offset, bases, width)

                identifiers = line[1:].split()

                if not identifiers:
                    raise ValueError("Reference contig has no name")

                name = identifiers[0].decode("ascii")

                if name in seen:
                    raise ValueError("Duplicate reference contig: " + name)

                seen.add(name)
                length, offset, bases, width, short = 0, stream.tell(), 0, 0, False
                continue

            sequence = line.rstrip(b"\r\n")

            if name is None or not sequence or short:
                raise ValueError("Invalid reference FASTA wrapping")

            if not bases:
                bases, width = len(sequence), len(line)

            if len(sequence) > bases or len(line) > width:
                raise ValueError("Inconsistent reference FASTA line width")

            short = len(sequence) < bases or len(line) < width
            length += len(sequence)

        if name is None:
            raise ValueError("Empty reference FASTA")

        _row(output, name, length, offset, bases, width)


def _row(output, name, length, offset, bases, width):
    if not length:
        raise ValueError("Empty reference contig: " + name)

    output.write(f"{name}\t{length}\t{offset}\t{bases}\t{width}\n")


def _verify(path, expected):
    if files.digest(path) != expected:
        raise ValueError("Prepared reference differs from its configured SHA-256: " + str(path))
