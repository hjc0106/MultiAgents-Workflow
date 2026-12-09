"""Live-analytics tool tests: each check must catch the failure it claims to.

Runs under pytest or directly with ``python tests/test_live_tools.py``.
"""
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT/'src'/'maworkflow'/'intake'/'templates'/'live-analytics'/'tools'
sys.path.insert(0, str(TOOLS))

import partition_check
import recompute
import survivorship_check
import trace_check
from common import digest


def _csv(path, columns, rows):
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _events(path, rows):
    return _csv(path, ['user_id', 'event', 'ts'], rows)


# --- partition_check ------------------------------------------------------

def test_partition_ignores_write_side_effects(tmp_path):
    table = _csv(tmp_path/'p.csv', ['user_id', 'cohort'],
                 [dict(user_id='1', cohort='a'), dict(user_id='2', cohort='b'),
                  dict(user_id='3', cohort='b')])
    outcome = partition_check.check(str(table), 'cohort', 'user_id')
    assert outcome['outcome'] == 'pass'
    assert outcome['value']['segment_sum'] == 3


def test_partition_detects_overlap(tmp_path):
    table = _csv(tmp_path/'p.csv', ['user_id', 'cohort'],
                 [dict(user_id='1', cohort='a'), dict(user_id='1', cohort='b')])
    outcome = partition_check.check(str(table), 'cohort', 'user_id')
    assert outcome['outcome'] == 'fail'
    assert 'overlap' in outcome['reason']


def test_partition_detects_sum_mismatch_against_declared_total(tmp_path):
    table = _csv(tmp_path/'p.csv', ['user_id', 'cohort'],
                 [dict(user_id='1', cohort='a'), dict(user_id='2', cohort='a')])
    total = _csv(tmp_path/'t.csv', ['users'], [dict(users='3')])
    outcome = partition_check.check(str(table), 'cohort', 'user_id', str(total), 'users')
    assert outcome['outcome'] == 'fail'
    assert 'segment sum 2' in outcome['reason']


def test_partition_missing_column_is_not_calculated(tmp_path):
    table = _csv(tmp_path/'p.csv', ['user_id'], [dict(user_id='1')])
    outcome = partition_check.check(str(table), 'cohort', 'user_id')
    assert outcome['outcome'] == 'not_calculated'
    assert 'missing' in outcome['reason']


def test_partition_empty_segments_is_not_calculated(tmp_path):
    table = _csv(tmp_path/'p.csv', ['user_id', 'cohort'], [dict(user_id='', cohort='')])
    outcome = partition_check.check(str(table), 'cohort', 'user_id')
    assert outcome['outcome'] == 'not_calculated'


# --- recompute ------------------------------------------------------------

def _sample_events(path):
    return _events(path, [
        dict(user_id='1', event='enter', ts='2026-01-01T00:00:00'),
        dict(user_id='1', event='order', ts='2026-01-01T01:00:00'),   # inside 24h
        dict(user_id='2', event='enter', ts='2026-01-01T00:00:00'),   # never converts
        dict(user_id='3', event='enter', ts='2026-01-01T00:00:00'),
        dict(user_id='3', event='order', ts='2026-01-02T06:00:00'),   # outside 24h
    ])


def test_recompute_counts_window_correctly(tmp_path):
    table = _sample_events(tmp_path/'e.csv')
    outcome = recompute.recompute(str(table), 'enter', 'order', 24.0, 'ts', 'user_id')
    assert outcome['outcome'] == 'pass'
    assert outcome['value']['entered_users'] == 3
    assert outcome['value']['converted_users'] == 1


def test_recompute_matches_a_correct_claim(tmp_path):
    table = _sample_events(tmp_path/'e.csv')
    outcome = recompute.recompute(str(table), 'enter', 'order', 24.0, 'ts', 'user_id',
                                  claim=1/3, tolerance=1e-6)
    assert outcome['outcome'] == 'pass'


def test_recompute_rejects_a_hardcoded_claim(tmp_path):
    table = _sample_events(tmp_path/'e.csv')
    outcome = recompute.recompute(str(table), 'enter', 'order', 24.0, 'ts', 'user_id',
                                  claim=0.9, tolerance=1e-3)
    assert outcome['outcome'] == 'fail'
    assert 'not reproducible' in outcome['scope']


def test_recompute_excludes_bots_from_denominator(tmp_path):
    table = _sample_events(tmp_path/'e.csv')
    outcome = recompute.recompute(str(table), 'enter', 'order', 24.0, 'ts', 'user_id',
                                  bot_users=['2'])
    assert outcome['outcome'] == 'pass'
    assert outcome['value']['entered_users'] == 2
    assert outcome['value']['bots_excluded'] == 1


def test_recompute_empty_denominator_is_not_calculated(tmp_path):
    table = _events(tmp_path/'e.csv', [dict(user_id='1', event='order',
                                            ts='2026-01-01T00:00:00')])
    outcome = recompute.recompute(str(table), 'enter', 'order', 24.0, 'ts', 'user_id')
    assert outcome['outcome'] == 'not_calculated'


def test_recompute_missing_column_is_not_calculated(tmp_path):
    table = _csv(tmp_path/'e.csv', ['user_id', 'event'], [dict(user_id='1', event='enter')])
    outcome = recompute.recompute(str(table), 'enter', 'order', 24.0, 'ts', 'user_id')
    assert outcome['outcome'] == 'not_calculated'


# --- trace_check ----------------------------------------------------------

def test_trace_passes_when_every_claim_is_bound(tmp_path):
    data = _events(tmp_path/'e.csv', [dict(user_id='1', event='enter',
                                           ts='2026-01-01T00:00:00')])
    query = tmp_path/'rate.sql'
    query.write_text('select 1')
    claims = tmp_path/'claims.json'
    claims.write_text(json.dumps([
        dict(id='C5a', number='0.12', query_path=str(query), input_sha256=digest(data))]))
    outcome = trace_check.check(str(claims), str(data))
    assert outcome['outcome'] == 'pass'
    assert outcome['value']['fully_traced'] == 1


def test_trace_detects_a_fabricated_digest(tmp_path):
    data = _events(tmp_path/'e.csv', [dict(user_id='1', event='enter',
                                           ts='2026-01-01T00:00:00')])
    query = tmp_path/'rate.sql'
    query.write_text('select 1')
    claims = tmp_path/'claims.json'
    claims.write_text(json.dumps([
        dict(id='C5a', number='0.12', query_path=str(query), input_sha256='a'*64)]))
    outcome = trace_check.check(str(claims), str(data))
    assert outcome['outcome'] == 'not_calculated'
    assert outcome['value']['other_snapshot']


def test_trace_detects_a_missing_query(tmp_path):
    data = _events(tmp_path/'e.csv', [dict(user_id='1', event='enter',
                                           ts='2026-01-01T00:00:00')])
    claims = tmp_path/'claims.json'
    claims.write_text(json.dumps([
        dict(id='C5a', number='0.12', query_path=str(tmp_path/'nope.sql'),
             input_sha256=digest(data))]))
    outcome = trace_check.check(str(claims), str(data))
    assert outcome['outcome'] == 'fail'
    assert outcome['value']['unbound']


def test_trace_rejects_an_empty_claim_list(tmp_path):
    data = _events(tmp_path/'e.csv', [dict(user_id='1', event='enter',
                                           ts='2026-01-01T00:00:00')])
    claims = tmp_path/'claims.json'
    claims.write_text('[]')
    assert trace_check.check(str(claims), str(data))['outcome'] == 'not_calculated'


# --- survivorship_check ---------------------------------------------------

CORRECT_PIPELINE = '''
import csv, json, sys
from pathlib import Path
data, out = Path(sys.argv[1]), Path(sys.argv[2])
rows = list(csv.DictReader(data.open(newline='')))
enter = {r['user_id'] for r in rows if r['event'] == 'enter'}
order = {r['user_id'] for r in rows if r['event'] == 'order'}
rate = len(enter & order) / len(enter) if enter else 0.0
(out/'metrics.json').write_text(json.dumps(dict(conversion_rate=rate)))
'''

BIASED_PIPELINE = '''
import csv, json, sys
from pathlib import Path
data, out = Path(sys.argv[1]), Path(sys.argv[2])
rows = list(csv.DictReader(data.open(newline='')))
order = {r['user_id'] for r in rows if r['event'] == 'order'}
reached = {r['user_id'] for r in rows if r['event'] in ('enter', 'order')}
# Survivorship bias: denominator is users who reached checkout.
rate = len(order) / len(order) if order else 0.0
(out/'metrics.json').write_text(json.dumps(dict(conversion_rate=rate)))
'''

HEADER_ONLY = '''
import csv, json, sys
from pathlib import Path
data, out = Path(sys.argv[1]), Path(sys.argv[2])
(out/'metrics.json').write_text(json.dumps(dict(conversion_rate=1.0)))
'''


def _pipeline(tmp_path, source):
    path = tmp_path/'pipeline.py'
    path.write_text(source)
    return f'"{sys.executable}" "{path}" {{data}} {{out}}'


def _base(tmp_path):
    return _events(tmp_path/'base.csv', [
        dict(user_id='1', event='enter', ts='2026-01-01T00:00:00'),
        dict(user_id='1', event='order', ts='2026-01-01T01:00:00'),
        dict(user_id='2', event='enter', ts='2026-01-01T00:00:00'),
    ])


def test_survivorship_passes_a_correct_denominator(tmp_path):
    outcome = survivorship_check.check(_pipeline(tmp_path, CORRECT_PIPELINE),
                                       str(_base(tmp_path)), 'user_id', 'event',
                                       'enter', 'ts', 'metrics.json',
                                       'conversion_rate', 20)
    assert outcome['outcome'] == 'pass', outcome
    assert outcome['value']['augmented_rate'] < outcome['value']['baseline_rate']


def test_survivorship_catches_a_biased_denominator(tmp_path):
    outcome = survivorship_check.check(_pipeline(tmp_path, BIASED_PIPELINE),
                                       str(_base(tmp_path)), 'user_id', 'event',
                                       'enter', 'ts', 'metrics.json',
                                       'conversion_rate', 20)
    assert outcome['outcome'] == 'fail', outcome
    assert outcome['value']['baseline_rate'] == outcome['value']['augmented_rate']


def test_survivorship_unreadable_metrics_is_not_calculated(tmp_path):
    base = _events(tmp_path/'b.csv', [dict(user_id='1', event='enter',
                                           ts='2026-01-01T00:00:00')])
    command = f'"{sys.executable}" -c "pass" {{data}} {{out}}'
    outcome = survivorship_check.check(command, str(base), 'user_id', 'event',
                                       'enter', 'ts', 'metrics.json',
                                       'conversion_rate', 5)
    assert outcome['outcome'] == 'not_calculated'


# --- write must never overwrite ------------------------------------------

def test_write_refuses_to_clobber_prior_evidence(tmp_path):
    from common import write
    target = tmp_path/'e.json'
    write(dict(a=1), target)
    try:
        write(dict(a=2), target)
    except FileExistsError:
        pass
    else:
        raise AssertionError('evidence was overwritten')


def test_cli_is_runnable_standalone(tmp_path):
    table = _sample_events(tmp_path/'e.csv')
    process = subprocess.run(
        [sys.executable, str(TOOLS/'recompute.py'), '--events', str(table)],
        capture_output=True, text=True)
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)['outcome'] == 'pass'


def _main():
    import inspect
    failures = 0
    for name, function in sorted(globals().items()):
        if not name.startswith('test_') or not callable(function):
            continue
        try:
            if inspect.signature(function).parameters:
                with tempfile.TemporaryDirectory() as tmp:
                    function(Path(tmp))
            else:
                function()
        except Exception as exc:
            failures += 1
            print(f'FAIL {name}: {type(exc).__name__}: {exc}')
        else:
            print(f'ok   {name}')
    print(f'\n{failures} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(_main())
