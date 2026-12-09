#!/usr/bin/env python3
"""Trace a reported number back to a query and a data snapshot.

Two independent things are checked, because they fail differently:

1. **Every claim is bound.** Each reported number must name the SQL (or script)
   that produced it and the digest of the input snapshot it ran against.
2. **The digest is real.** The recorded digest is recomputed from the actual
   input file. A hand-written or copied digest is detected here.

A claim whose digest matches the current file is ``pass``. A claim that names a
different snapshot is ``not_calculated`` -- the number may be correct for *that*
snapshot; this run simply cannot confirm it.

Usage:
  python trace_check.py --claims claims.json --input events.csv \
      --out evidence/trace.json

claims.json:
  [{"id": "C5a", "number": "0.12", "query_path": "sql/rate.sql",
    "input_sha256": "39934c0e..."}]
"""
import argparse
import json
import sys
from pathlib import Path

from common import digest, not_calculated, result, write


def check(claims_path, input_path):
    try:
        claims = json.loads(Path(claims_path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return not_calculated('trace_check', f'claims file unreadable: {exc}')
    if not isinstance(claims, list):
        return not_calculated('trace_check', 'claims file must hold a JSON list')
    if not claims:
        return not_calculated('trace_check', 'no claims to trace',
                              'an empty claim list proves nothing')

    source = Path(input_path)
    if not source.is_file():
        return not_calculated('trace_check', f'input snapshot missing: {input_path}')
    actual = digest(source)

    traced, unbound, mismatched, other_snapshot = [], [], [], []
    for entry in claims:
        claim_id = entry.get('id', '(unnamed)')
        number = entry.get('number')
        query_path = entry.get('query_path')
        recorded = entry.get('input_sha256')

        if number in (None, '') or not query_path:
            unbound.append(dict(id=claim_id, missing='number' if number in (None, '') else 'query_path'))
            continue
        query = Path(query_path)
        if not query.is_file():
            unbound.append(dict(id=claim_id, missing=f'query file not found: {query_path}'))
            continue
        if not isinstance(recorded, str) or len(recorded) != 64:
            unbound.append(dict(id=claim_id, missing='input_sha256'))
            continue
        traced.append(dict(id=claim_id, number=number, query_path=query_path,
                           query_sha256=digest(query)))
        if recorded.lower() == actual:
            continue
        if len(recorded) == 64 and all(c in '0123456789abcdef' for c in recorded.lower()):
            other_snapshot.append(dict(id=claim_id, recorded=recorded, current=actual))
        else:
            unbound.append(dict(id=claim_id, missing='input_sha256 is not a hex digest'))

    value = dict(claims=len(claims), fully_traced=len(traced) - len(other_snapshot),
                 unbound=unbound, other_snapshot=other_snapshot,
                 input=dict(path=str(source), sha256=actual))

    if unbound:
        return result('trace_check', 'fail',
                      f'{len(unbound)} claim(s) missing a number, query or digest',
                      value, 'binding only; does not re-execute the query')
    if other_snapshot:
        return result('trace_check', 'not_calculated',
                      f'{len(other_snapshot)} claim(s) bound to a different snapshot',
                      value,
                      'the numbers may be correct for that other snapshot; this run cannot confirm them')
    return result('trace_check', 'pass', None, value,
                  'digest binding verified; query correctness is not re-executed here')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claims', required=True)
    parser.add_argument('--input', required=True)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    payload = check(args.claims, args.input)
    if args.out:
        write(payload, args.out)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if payload['outcome'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
