"""Portable identities and fail-closed evidence IO (never edit an input)."""
import csv
import hashlib
import json
from pathlib import Path, PurePosixPath


def require(condition, message):
    # Explicit exceptions stay active under python -O, unlike assertions.
    if not condition:
        raise ValueError(message)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def safe_path(root, name):
    relative = PurePosixPath(name)
    require(not relative.is_absolute() and '..' not in relative.parts and '\\' not in name,
            'Unsafe evidence path: ' + name)
    result = (Path(root) / relative).resolve()
    require(result.is_relative_to(Path(root).resolve()), 'Evidence path escapes root')
    return result


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'Duplicate JSON key: ' + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=unique)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
                    encoding='utf-8', newline='\n')


def csv_rows(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows, fields=None):
    rows = list(rows)
    fields = fields or (list(rows[0]) if rows else [])
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def verify_manifest(root):
    root = Path(root).resolve()
    manifest = read_json(Path(root) / 'manifest.json')
    require(bool(manifest['files']), 'Empty evidence manifest')
    # Verify both directions. An additional file must not enter a reviewer
    # evidence tree unnoticed even if every listed file still hashes correctly.
    found = {p.relative_to(root).as_posix() for p in root.rglob('*')
             if p.is_file() and p != root / 'manifest.json'}
    expected = set(manifest['files'])
    require(found == expected, 'Evidence coverage mismatch: missing=' + str(sorted(expected-found))
            + '; unlisted=' + str(sorted(found-expected)))
    for name, identity in manifest['files'].items():
        path = safe_path(root, name)
        require(path.is_file(), 'Missing evidence: ' + name)
        require(path.stat().st_size == identity['bytes'] and sha(path) == identity['sha256'],
                'Changed evidence: ' + name)
    return {'files_verified': len(manifest['files']), 'manifest_sha256': sha(Path(root) / 'manifest.json')}
