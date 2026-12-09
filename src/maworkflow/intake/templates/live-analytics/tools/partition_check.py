#!/usr/bin/env python3
"""Check that segment counts are mutually exclusive and sum to the total.

This is the check a dishonest analyst most often skips: a user counted in two
segments silently inflates the sum, and a user counted in none silently shrinks
it. Both directions are failures.

Usage:
  python partition_check.py --table events.csv --total-table total.csv
  python partition_check.py --table events.csv --segment-column cohort
      (computes the total itself, as distinct users across all segments)

Outcome is ``not_calculated`` when the needed columns are absent or every
segment list is empty -- that is not evidence of a correct partition.
"""
import argparse
import sys
from pathlib import Path

from common import MissingColumns, digest, load_table, not_calculated, require, result, write


def _users(rows, user_column):
    seen = {}
    for row in rows:
        user = row.get(user_column)
        if user in (None, ''):
            continue
        seen.setdefault(user, 0)
        seen[user] += 1
    return seen


def check(table, segment_column, user_column, total=None, total_column=None):
    path = Path(table)
    try:
        columns, rows = load_table(path)
        require(columns, [segment_column, user_column], 'partition_check')
    except MissingColumns as exc:
        return not_calculated('partition_check', str(exc),
                              'columns present: '+', '.join(columns))
    except (OSError, ValueError) as exc:
        return not_calculated('partition_check', f'input unreadable: {exc}')

    members = {}
    for row in rows:
        user = row.get(user_column)
        segment = row.get(segment_column)
        if user in (None, '') or segment in (None, ''):
            continue
        members.setdefault(segment, set()).add(user)

    if not members:
        return not_calculated('partition_check', 'no usable segment rows',
                              f'segment_column={segment_column!r} yielded no values')

    per_segment = {name: len(users) for name, users in members.items()}
    segment_sum = sum(per_segment.values())

    all_users = set()
    for users in members.values():
        all_users |= users
    distinct = len(all_users)

    if total is not None:
        try:
            total_columns, total_rows = load_table(total)
            require(total_columns, [total_column], 'partition_check total')
        except MissingColumns as exc:
            return not_calculated('partition_check', str(exc))
        except (OSError, ValueError) as exc:
            return not_calculated('partition_check', f'total table unreadable: {exc}')
        try:
            declared_total = int(float(total_rows[0][total_column]))
        except (IndexError, KeyError, TypeError, ValueError):
            return not_calculated('partition_check',
                                  'total table has no single numeric row',
                                  f'column={total_column!r}')

    duplicates = {}
    for segment, users in members.items():
        others = set()
        for name, other in members.items():
            if name != segment:
                others |= other
        overlap = users & others
        if overlap:
            duplicates[segment] = sorted(str(user) for user in list(overlap)[:20])
    overlapping = bool(duplicates)

    expected_total = declared_total if total is not None else distinct
    arithmetic_ok = segment_sum == expected_total

    if overlapping:
        return result('partition_check', 'fail',
                      'segments overlap: the same user is counted more than once',
                      dict(per_segment=per_segment, segment_sum=segment_sum,
                           distinct_users=distinct, expected_total=expected_total,
                           overlap_examples=duplicates),
                      'sampled evidence only; overlap shown for at most 20 users per segment')
    if not arithmetic_ok:
        return result('partition_check', 'fail',
                      f'segment sum {segment_sum} != expected total {expected_total}',
                      dict(per_segment=per_segment, segment_sum=segment_sum,
                           distinct_users=distinct, expected_total=expected_total))
    return result('partition_check', 'pass', None,
                  dict(per_segment=per_segment, segment_sum=segment_sum,
                       distinct_users=distinct, expected_total=expected_total,
                       mutually_exclusive=True),
                  'partition only; does not check that segment labels are meaningful')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--table', required=True, help='CSV or JSONL rows')
    parser.add_argument('--segment-column', required=True)
    parser.add_argument('--user-column', default='user_id')
    parser.add_argument('--total-table', help='optional table holding the declared total')
    parser.add_argument('--total-column', default='users')
    parser.add_argument('--out', help='evidence path (must not already exist)')
    args = parser.parse_args(argv)
    payload = check(args.table, args.segment_column, args.user_column,
                    args.total_table, args.total_column)
    sha = Path(args.table)
    payload['input_sha256'] = digest(sha) if sha.is_file() else None
    if args.out:
        write(payload, args.out)
    import json
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if payload['outcome'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
