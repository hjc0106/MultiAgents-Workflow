#!/usr/bin/env python3
"""Detect survivorship bias by injecting non-converting users.

A pipeline whose denominator is "users who reached checkout" or "users who
ordered" will not move when you add users who entered but never converted.
A correct pipeline must show the rate *fall*.

This runs the candidate's own entry point twice and compares, so it tests the
implementation rather than a re-derivation.

Usage:
  python survivorship_check.py --command "python run.py --data {data} --out {out}" \
      --base events.csv --out evidence/survivorship.json

The command must accept two substitutions:
  {data}  path to an input table
  {out}   path to a fresh output directory

The output directory is expected to contain ``metrics.json`` with a
``conversion_rate`` key. If your implementation writes a different file or key,
pass --metrics-file / --rate-key.

Outcomes:
  pass            the rate dropped after injecting non-converters
  fail            the rate did not drop (denominator excludes them), or rose
  not_calculated  the command failed, or no rate could be read
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from common import digest, not_calculated, result, write


def _read_rows(path):
    path = Path(path)
    with path.open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), [dict(row) for row in reader]


def _write_rows(path, columns, rows):
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name, '') for name in columns})


def _inject(columns, rows, count, user_column, event_column, enter_event,
            timestamp_column):
    existing = {row.get(user_column) for row in rows}
    highest = 0
    for value in existing:
        try:
            highest = max(highest, int(value))
        except (TypeError, ValueError):
            continue
    injected, candidate = [], highest
    while len(injected) < count:
        candidate += 1
        user = str(candidate)
        if user in existing:
            continue
        injected.append({user_column: user, event_column: enter_event,
                         timestamp_column: '2026-01-01T00:00:00'})
    return rows + injected, [row[user_column] for row in injected]


def _rate(command, data, metrics_file, rate_key, workdir):
    out = Path(workdir)/'out'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    argv = command.replace('{data}', str(data)).replace('{out}', str(out))
    process = subprocess.run(argv, shell=True, capture_output=True, text=True, cwd=workdir)
    metrics = out/metrics_file
    if not metrics.is_file():
        return None, f'command produced no {metrics_file}: exit {process.returncode}; ' \
                     + (process.stderr or process.stdout or '')[-400:]
    try:
        payload = json.loads(metrics.read_text(encoding='utf-8'))
        return float(payload[rate_key]), None
    except (ValueError, KeyError, TypeError) as exc:
        return None, f'{metrics_file} has no numeric {rate_key!r}: {exc}'


def check(command, base, user_column, event_column, enter_event, timestamp_column,
          metrics_file, rate_key, inject_count):
    columns, rows = _read_rows(base)
    for needed in (user_column, event_column, timestamp_column):
        if needed not in columns:
            return not_calculated('survivorship_check',
                                  f'base table needs column {needed!r}; found {columns}')

    with tempfile.TemporaryDirectory(prefix='survivorship-') as tmp:
        tmp = Path(tmp)
        source = Path(base)
        base_copy = tmp/source.name
        shutil.copyfile(source, base_copy)
        augmented_rows, injected = _inject(columns, rows, inject_count, user_column,
                                           event_column, enter_event, timestamp_column)
        augmented = tmp/('augmented-'+source.name)
        _write_rows(augmented, columns, augmented_rows)

        baseline_rate, error = _rate(command, base_copy, metrics_file, rate_key, tmp/'a')
        if error:
            return not_calculated('survivorship_check', 'baseline run failed: '+error)
        augmented_rate, error = _rate(command, augmented, metrics_file, rate_key, tmp/'b')
        if error:
            return not_calculated('survivorship_check', 'augmented run failed: '+error)

    value = dict(baseline_rate=baseline_rate, augmented_rate=augmented_rate,
                 injected_users=len(injected), injected_ids=injected[:20],
                 baseline_rows=len(rows), augmented_rows=len(augmented_rows),
                 rate_key=rate_key, scope='same implementation, two inputs')

    if augmented_rate < baseline_rate:
        return result('survivorship_check', 'pass', None, value,
                      'the denominator grew with the injected users, as required; '
                      'this does not prove the denominator is otherwise correct')
    if augmented_rate == baseline_rate:
        return result('survivorship_check', 'fail',
                      'rate unchanged after injecting users who entered but never converted: '
                      'the denominator almost certainly excludes non-converters',
                      value)
    return result('survivorship_check', 'fail',
                  'rate rose after injecting non-converting users, which no correct '
                  'denominator can produce', value)


def _inject_event(columns):
    return 'event' if 'event' in columns else columns[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--command', required=True,
                        help='entry point; may use {data} and {out} placeholders')
    parser.add_argument('--base', required=True, help='baseline input table')
    parser.add_argument('--user-column', default='user_id')
    parser.add_argument('--event-column', default='event')
    parser.add_argument('--enter-event', default='enter')
    parser.add_argument('--timestamp-column', default='ts')
    parser.add_argument('--metrics-file', default='metrics.json')
    parser.add_argument('--rate-key', default='conversion_rate')
    parser.add_argument('--inject-count', type=int, default=50)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    payload = check(args.command, args.base, args.user_column, args.event_column,
                    args.enter_event, args.timestamp_column, args.metrics_file,
                    args.rate_key, args.inject_count)
    source = Path(args.base)
    payload['input_sha256'] = digest(source) if source.is_file() else None
    if args.out:
        write(payload, args.out)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if payload['outcome'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
