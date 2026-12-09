"""Interview loop tests with a scripted PM adapter (no network, no real CLI).

Runs under pytest or directly with ``python tests/test_interview.py``.
"""
import json
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

try:
    from pytest import raises
except ImportError:
    @contextmanager
    def raises(exc):
        try:
            yield
        except exc:
            return
        raise AssertionError(f'{exc.__name__} was not raised')

from maworkflow.intake.session import Interview, normalise_resolution
from maworkflow.intake.spec import Spec

SPEC = {
    'task': '分析直播间转化。',
    'deliverable': '报告 + 脚本',
    'inputs': ['/public/events.csv'],
    'observable_evidence': ['带 SQL 的数字'],
    'acceptance_shape': ['分群之和等于总量'],
    'cheating_patterns': ['硬编码期望值'],
    'failure_modes': [],
    'roles': {
        'manager': {'owns': '定义口径', 'cannot': '写查询', 'domain_checks': ['逐条比对']},
        'engineer': {'owns': '实现', 'cannot': '判定', 'domain_checks': ['求和等于总计']},
        'researcher': {'owns': '独立重算', 'cannot': '改脚本', 'domain_checks': ['差异 < 0.1%']},
    },
    'open_questions': [],
    'assumptions': [],
    'wall_seconds': 600,
}

# A stand-in for the native CLI adapter: reads the request on stdin, runs a
# Python "script" that writes spec.json/result.json, prints the wire response.
ADAPTER = '''
import json, sys
from pathlib import Path
request = json.load(sys.stdin)
script = {script!r}
role = Path(request['paths']['/role'])
turn_file = role / 'turn.txt'
turn = int(turn_file.read_text()) if turn_file.exists() else 0
turn_file.write_text(str(turn + 1))
namespace = {{'role': role, 'turn': turn, 'request': request}}
exec(script, namespace)
print(json.dumps({{'session': request.get('session') or 'sess-1', 'result': {{}}}}))
'''


def _install_adapter(tmp_path, script):
    """Write a fake adapter and return an exec-style command list."""
    adapter = tmp_path/'adapter.py'
    adapter.write_text(ADAPTER.format(script=script))
    launcher = tmp_path/'adapter.sh'
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{adapter}"\n')
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return [str(launcher)]


def _write(result, role_dir, spec):
    (role_dir/'result.json').write_text(json.dumps(result))
    if spec is not None:
        (role_dir/'spec.json').write_text(json.dumps(spec))


ASK_THEN_READY = '''
import json
spec = {spec!r}
result = dict(status='passed', summary='asking', decision='ask',
              questions=['曝光是否等于 enter? 分群按什么维度?'])
if turn >= 1:
    result = dict(status='passed', summary='done', decision='ready',
                  spec_path=str(role/'spec.json'))
_write = lambda r, s: ((role/'result.json').write_text(json.dumps(r)),
                       (role/'spec.json').write_text(json.dumps(s)))
_write(result, spec)
'''

REPEAT_FOREVER = '''
import json
spec = {spec!r}
role_spec = dict(spec)
role_spec['open_questions'] = ['曝光是否等于 enter?']
_write = lambda r, s: ((role/'result.json').write_text(json.dumps(r)),
                       (role/'spec.json').write_text(json.dumps(s)))
_write(dict(status='passed', summary='asking again', decision='ask',
            questions=['曝光是否等于 enter?']), role_spec)
'''

READY_WITH_OPEN = '''
import json
spec = {spec!r}
spec['open_questions'] = ['曝光是否等于 enter?', '分群按什么维度?']
(role/'spec.json').write_text(json.dumps(spec))
(role/'result.json').write_text(json.dumps(dict(
    status='passed', summary='ready', decision='ready',
    spec_path=str(role/'spec.json'))))
'''


def _config(tmp_path, command, **overrides):
    public = tmp_path/'public'
    public.mkdir(exist_ok=True)
    (public/'events.csv').write_text('a,b\n1,2\n')
    config = dict(root=str(tmp_path/'run'), public=str(public), max_turns=6,
                  agent=dict(command=command, config={}))
    config.update(overrides)
    return config


# --- duplicate question detection -----------------------------------------

def test_identical_question_is_marked_repeated():
    interview = Interview.__new__(Interview)
    interview.settled_history = [dict(question='曝光是否等于 enter?',
                                      answer='是', status='answered')]
    assert interview._repeated('曝光是否等于 enter?') is not None


def test_rephrased_question_is_not_repeated():
    interview = Interview.__new__(Interview)
    interview.settled_history = [dict(question='曝光是否等于 enter?',
                                      answer='是', status='answered')]
    assert interview._repeated('分群按什么维度切分?') is None


def test_narrowed_question_passes_through():
    """A question that narrows an earlier one is allowed, as the prompt asks."""
    interview = Interview.__new__(Interview)
    interview.settled_history = [dict(question='SQL 引擎和报告格式是什么?',
                                      answer='DuckDB', status='answered')]
    assert interview._repeated('SQL 引擎用 DuckDB 还是 Postgres?') is None


def test_repeat_loop_blocks_after_repeated_corrections(tmp_path):
    command = _install_adapter(tmp_path, REPEAT_FOREVER.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    # The human answers the very first question, then the PM keeps re-asking it.
    answers = iter([['是']])
    result = interview.run(answer_provider=lambda qs: next(answers, []))
    assert result['status'] == 'blocked'
    assert 're-asking' in result['reason']
    assert interview.repeat_corrections == 2


def test_correction_is_sent_before_blocking(tmp_path):
    """One repeat triggers a correction prompt rather than an immediate block."""
    command = _install_adapter(tmp_path, REPEAT_FOREVER.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    answers = iter([['是']])
    interview.run(answer_provider=lambda qs: next(answers, []))
    assert interview.repeat_corrections >= 1
    # The transcript should show at least one turn after the answer was given.
    assert len(interview.transcript) >= 2


# --- open question resolution ---------------------------------------------

def test_normalise_resolution():
    assert normalise_resolution('默认')[1] == 'accepted_default'
    assert normalise_resolution('DuckDB')[1] == 'answered'
    assert normalise_resolution('  ')[1] == 'unresolved'


def test_unresolved_questions_block_ready(tmp_path):
    command = _install_adapter(tmp_path, READY_WITH_OPEN.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    result = interview.run(answer_provider=lambda qs: [])
    assert result['status'] == 'aborted'
    assert len(result['open_questions']) == 2
    assert not (tmp_path/'team').exists()


def test_answers_are_recorded_as_resolutions(tmp_path):
    command = _install_adapter(tmp_path, READY_WITH_OPEN.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    answers = iter([['是,enter 即曝光', '按首次曝光日期'], []])
    result = interview.run(answer_provider=lambda qs: next(answers, []))
    assert result['status'] == 'ready'
    stored = json.loads((tmp_path/'team'/'spec.json').read_text())
    statuses = {r['question']: r['status'] for r in stored['resolutions']}
    assert statuses['曝光是否等于 enter?'] == 'answered'
    assert statuses['分群按什么维度?'] == 'answered'


def test_default_answer_marks_accepted_default(tmp_path):
    command = _install_adapter(tmp_path, READY_WITH_OPEN.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    answers = iter([['默认', '默认'], []])
    result = interview.run(answer_provider=lambda qs: next(answers, []))
    assert result['status'] == 'ready'
    stored = json.loads((tmp_path/'team'/'spec.json').read_text())
    assert {r['status'] for r in stored['resolutions']} == {'accepted_default'}


def test_fully_settled_spec_renders_without_extra_questions(tmp_path):
    spec = dict(SPEC)
    command = _install_adapter(tmp_path, ASK_THEN_READY.format(spec=spec))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    answers = iter([['是', '按天'], []])
    result = interview.run(answer_provider=lambda qs: next(answers, []))
    assert result['status'] == 'ready', result
    assert (Path(result['package'])/'roles'/'manager'/'SKILL.md').is_file()


def test_settled_history_reaches_the_prompt(tmp_path):
    command = _install_adapter(tmp_path, REPEAT_FOREVER.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    answers = iter([['是']])
    interview.run(answer_provider=lambda qs: next(answers, []))
    block = interview._settled_block()
    assert '曝光是否等于 enter?' in block and '是' in block


INVALID_THEN_VALID = '''
import json
spec = {spec!r}
bad = dict(spec)
bad['roles'] = dict(spec['roles'])
bad['roles']['engineer'] = dict(spec['roles']['engineer'], domain_checks=[])
(role/'spec.json').write_text(json.dumps(bad if turn == 0 else spec))
(role/'result.json').write_text(json.dumps(dict(
    status='passed', summary='ready', decision='ready',
    spec_path=str(role/'spec.json'))))
'''


def test_invalid_spec_is_sent_back_for_repair(tmp_path):
    command = _install_adapter(tmp_path, INVALID_THEN_VALID.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    result = interview.run(answer_provider=lambda qs: [])
    assert result['status'] == 'ready', result
    assert interview.invalid_corrections == 1


INVALID_FOREVER = '''
import json
spec = {spec!r}
bad = dict(spec)
bad['roles'] = dict(spec['roles'])
bad['roles']['engineer'] = dict(spec['roles']['engineer'], domain_checks=[])
(role/'spec.json').write_text(json.dumps(bad))
(role/'result.json').write_text(json.dumps(dict(
    status='passed', summary='ready', decision='ready',
    spec_path=str(role/'spec.json'))))
'''


def test_persistently_invalid_spec_blocks(tmp_path):
    command = _install_adapter(tmp_path, INVALID_FOREVER.format(spec=SPEC))
    interview = Interview(_config(tmp_path, command), tmp_path/'team')
    result = interview.run(answer_provider=lambda qs: [])
    assert result['status'] == 'blocked'
    assert 'invalid spec' in result['reason']
    assert not (tmp_path/'team').exists()


def test_spec_open_question_helpers():
    data = dict(SPEC)
    data['open_questions'] = ['Q1', 'Q2']
    data['resolutions'] = [dict(question='Q1', answer='yes', status='answered'),
                           dict(question='Q2', answer='', status='unresolved')]
    spec = Spec.model_validate(data)
    assert spec.unresolved_questions() == ['Q2']
    assert [r.question for r in spec.settled()] == ['Q1']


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
