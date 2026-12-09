"""Shared result helpers for live-analytics checks.

Every check returns one of three outcomes. ``not_calculated`` is not a softer
``fail``: it means the check could not be evaluated (missing column, missing
file, unreadable input) and therefore proves nothing about the deliverable.
"""
import hashlib
import json
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def result(check, outcome, reason=None, value=None, scope=None):
    return dict(check=check, outcome=outcome, reason=reason, value=value, scope=scope)


def not_calculated(check, reason, scope=None):
    return result(check, 'not_calculated', reason, None, scope)


def write(payload, path):
    """Persist evidence to a fresh path; never overwrite an existing record."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False, sort_keys=True)
        stream.write('\n')
    return path


def load_table(path):
    """Read a CSV or JSON-lines file into (columns, rows) without any dependency."""
    import csv
    path = Path(path)
    if path.suffix.lower() in ('.jsonl', '.ndjson'):
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        columns = sorted({key for row in rows for key in row})
        return columns, rows
    with path.open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), [dict(row) for row in reader]


def require(columns, needed, check):
    missing = [name for name in needed if name not in columns]
    if missing:
        raise MissingColumns(f'{check} needs columns {needed}; missing {missing}; found {columns}')


class MissingColumns(Exception):
    pass
