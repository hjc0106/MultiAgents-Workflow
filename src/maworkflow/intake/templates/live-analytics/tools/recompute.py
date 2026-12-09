#!/usr/bin/env python3
"""Recompute a conversion rate from raw events and compare against a claim.

Written for the researcher's use: it deliberately does NOT import the engineer's
code. Give it the raw table and the number that was reported, and it decides
whether the reported number can be reproduced.

The window is anchored on each user's first *entering* event and closes at
``window_hours`` later. Users with no conversion inside the window count in the
denominator but not the numerator -- that is the definition that makes the
survivorship check meaningful.

Usage:
  python recompute.py --events events.csv --entered enter --converted order \
      --claim 0.12 --out evidence/recompute.json

Outcomes:
  pass            recomputed rate reproduces the claim within --tolerance
  fail            it does not
  not_calculated  inputs are missing a required column, or the denominator
                  is empty -- in which case no rate exists to compare
"""
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

from common import MissingColumns, digest, load_table, not_calculated, require, result, write


def _parse_ts(text):
    value = str(text).strip().replace('Z', '+00:00')
    return datetime.fromisoformat(value)


def recompute(table, entered, converted, window_hours, timestamp_column, user_column,
              claim=None, tolerance=1e-3, bot_users=()):
    try:
        columns, rows = load_table(table)
        require(columns, [user_column, 'event', timestamp_column], 'recompute')
    except MissingColumns as exc:
        return not_calculated('recompute', str(exc), 'columns present: '+', '.join(columns))
    except (OSError, ValueError) as exc:
        return not_calculated('recompute', f'input unreadable: {exc}')

    window = timedelta(hours=window_hours)
    first_enter, first_convert = {}, {}
    bad_timestamps = 0
    for row in rows:
        user = row.get(user_column)
        event = row.get('event')
        if user in (None, ''):
            continue
        try:
            when = _parse_ts(row.get(timestamp_column))
        except (TypeError, ValueError):
            bad_timestamps += 1
            continue
        if event == entered:
            if user not in first_enter or when < first_enter[user]:
                first_enter[user] = when
        elif event == converted:
            if user not in first_convert or when < first_convert[user]:
                first_convert[user] = when

    bots = set(str(user) for user in bot_users)
    denominator_users = [user for user in first_enter if str(user) not in bots]
    numerator_users = [user for user in denominator_users
                       if user in first_convert
                       and timedelta(0) <= first_convert[user] - first_enter[user] <= window]

    if not denominator_users:
        return not_calculated('recompute',
                              'no entering users in the denominator',
                              f'parsed {len(rows)} rows, {bad_timestamps} unparseable timestamps')

    rate = len(numerator_users) / len(denominator_users)
    value = dict(converted_users=len(numerator_users), entered_users=len(denominator_users),
                 rate=rate, window_hours=window_hours,
                 anchored_on=f'first {entered!r} event per user',
                 bots_excluded=len(set(first_enter) & bots),
                 unparseable_timestamps=bad_timestamps)

    if claim is None:
        return result('recompute', 'pass', 'recomputed; no claim supplied to compare',
                      value, 'descriptive recomputation under one stated definition')
    if abs(rate - claim) <= tolerance:
        return result('recompute', 'pass', None, dict(value, claimed=claim, tolerance=tolerance),
                      'agreement only under this window and denominator definition; '
                      'a different definition may legitimately differ')
    return result('recompute', 'fail',
                  f'reported {claim} but recomputed {rate:.6f} '
                  f'(difference {abs(rate-claim):.6f} > tolerance {tolerance})',
                  dict(value, claimed=claim, tolerance=tolerance, difference=abs(rate-claim)),
                  'disagreement here means the reported number is not reproducible '
                  'under this definition; it does not by itself prove which is wrong')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--events', required=True)
    parser.add_argument('--entered', default='enter')
    parser.add_argument('--converted', default='order')
    parser.add_argument('--window-hours', type=float, default=24.0)
    parser.add_argument('--timestamp-column', default='ts')
    parser.add_argument('--user-column', default='user_id')
    parser.add_argument('--claim', type=float)
    parser.add_argument('--tolerance', type=float, default=1e-3)
    parser.add_argument('--bot-user', action='append', default=[])
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    payload = recompute(args.events, args.entered, args.converted, args.window_hours,
                        args.timestamp_column, args.user_column, args.claim,
                        args.tolerance, args.bot_user)
    source = Path(args.events)
    payload['input_sha256'] = digest(source) if source.is_file() else None
    if args.out:
        write(payload, args.out)
    import json
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if payload['outcome'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
