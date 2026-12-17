# bench/io.py
"""Deterministic file helpers shared by the result-bundle commands."""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path


class BenchError(Exception):
    """A user-facing refusal: bad input, unsafe overwrite or incomplete run."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gz_bytes(data: bytes) -> bytes:
    """Gzip with no name and mtime 0, so equal input gives identical bytes."""
    return gzip.compress(data, compresslevel=9, mtime=0)


def read_content(path) -> bytes:
    """Return a file's uncompressed bytes; *.gz files are decompressed."""
    path = Path(path)
    data = path.read_bytes()
    return gzip.decompress(data) if path.suffix == ".gz" else data


def parse_tsv(data: bytes) -> tuple[list[str], list[dict]]:
    reader = csv.DictReader(io.StringIO(data.decode()), delimiter="\t")
    rows = list(reader)
    return list(reader.fieldnames or []), rows


def tsv_bytes(fields: list[str], rows: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, delimiter="\t",
                            extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def json_bytes(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()


def write_files(directory, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = Path(directory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


@contextmanager
def staged_dir(final):
    """Build a directory in a hidden sibling, then rename it into place.

    Refuses an existing target; on any error the partial directory is removed,
    so a target either exists complete or not at all.
    """
    final = Path(final)
    if final.exists():
        raise BenchError(f"refusing to overwrite existing {final}")
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{final.name}.tmp-", dir=final.parent))
    try:
        yield tmp
        os.rename(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
