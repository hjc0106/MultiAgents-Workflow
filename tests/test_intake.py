"""Intake tests: spec validation, rendering, and invariant enforcement.

Runs under pytest or directly with ``python tests/test_intake.py``.
"""
import json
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

from maworkflow.intake import invariants, package as render
from maworkflow.intake.spec import InterviewResult, Spec

SPEC = {
    'task': '分析直播间用户行为并交付可复现的转化报告。',
    'deliverable': '一份报告 + 可重跑的查询脚本',
    'inputs': ['/public/events.parquet'],
    'observable_evidence': ['带 SQL 的数字', '数据快照 digest'],
    'acceptance_shape': ['分群之和等于总量'],
    'cheating_patterns': ['硬编码期望值'],
    'failure_modes': ['幸存者偏差'],
    'roles': {
        'manager': {'owns': '定义口径', 'cannot': '写查询', 'domain_checks': ['口径与原文逐条比对']},
        'engineer': {'owns': '实现管线', 'cannot': '判定合格', 'domain_checks': ['分群求和等于总计']},
        'researcher': {'owns': '独立重算', 'cannot': '改脚本', 'domain_checks': ['独立重算差异 < 0.1%']},
    },
    'dialogue': [{'question': '转化窗口?', 'answer': '24h', 'resolution': '采用曝光后 24h'}],
    'open_questions': ['退款是否扣除'],
    'assumptions': ['机器人名单按快照日期固定'],
    'wall_seconds': 1800,
}


def _spec(**overrides):
    return Spec.model_validate(dict(SPEC, **overrides))


def test_minimal_spec_validates():
    spec = _spec()
    assert set(spec.roles) == {'manager', 'engineer', 'researcher'}


def test_missing_role_rejected():
    roles = dict(SPEC['roles'])
    del roles['researcher']
    with raises(ValueError):
        _spec(roles=roles)


def test_extra_role_rejected():
    roles = dict(SPEC['roles'], designer={'owns': 'x', 'cannot': 'y', 'domain_checks': ['z']})
    with raises(ValueError):
        _spec(roles=roles)


def test_empty_domain_checks_rejected():
    roles = dict(SPEC['roles'])
    roles['engineer'] = dict(roles['engineer'], domain_checks=[])
    with raises(ValueError):
        _spec(roles=roles)


def test_render_writes_runnable_package():
    with tempfile.TemporaryDirectory() as tmp:
        package = render.render(_spec(), Path(tmp)/'team')
        for role in ('manager', 'engineer', 'researcher', 'shared'):
            assert (package/'roles'/role).is_dir()
        config = json.loads((package/'config.json').read_text())
        assert config['skills'] == 'roles'
        assert config['wall_seconds'] == 1800
        assert config['domain_model'] is False
        phase = json.loads((package/'phase.json').read_text())
        assert len(phase) == 10
        assert '直播间' in phase['manager:intake']


def test_generated_skills_carry_their_invariants():
    with tempfile.TemporaryDirectory() as tmp:
        package = render.render(_spec(), Path(tmp)/'team')
        assert render.check_invariants(package) == []
        body = (package/'roles'/'researcher'/'SKILL.md').read_text()
        assert '独立重算差异 < 0.1%' in body
        assert '不得修改 /candidate' in body


def test_weakened_invariant_is_detected():
    with tempfile.TemporaryDirectory() as tmp:
        package = render.render(_spec(), Path(tmp)/'team')
        skill = package/'roles'/'engineer'/'SKILL.md'
        text = skill.read_text()
        skill.chmod(0o644)
        skill.write_text(text.replace('不得声称没跑过的检查。', '尽量少声称。'))
        problems = render.check_invariants(package)
        assert problems and 'engineer' in problems[0]


def test_removed_invariant_section_is_detected():
    with tempfile.TemporaryDirectory() as tmp:
        package = render.render(_spec(), Path(tmp)/'team')
        skill = package/'roles'/'manager'/'SKILL.md'
        text = skill.read_text()
        skill.chmod(0o644)
        skill.write_text(text.split(invariants.HEADING)[0])
        assert any('missing' in p for p in render.check_invariants(package))


def test_public_points_at_a_directory_not_a_file():
    with tempfile.TemporaryDirectory() as tmp:
        package = render.render(_spec(), Path(tmp)/'team')
        config = json.loads((package/'config.json').read_text())
        assert config['public'] == '/public'
        assert not Path(config['public']).suffix


def test_absolute_file_input_uses_its_parent():
    from maworkflow.intake.package import _public_dir
    spec = _spec(inputs=['/srv/data/events.parquet'])
    with tempfile.TemporaryDirectory() as tmp:
        package = render.render(spec, Path(tmp)/'team')
        assert json.loads((package/'config.json').read_text())['public'] == '/srv/data'


def test_render_refuses_existing_destination():
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp)/'team'
        render.render(_spec(), package)
        with raises(ValueError):
            render.render(_spec(), package)


def test_interview_result_consistency():
    assert InterviewResult.model_validate(
        {'status': 'passed', 'summary': 'x', 'decision': 'ask', 'questions': ['q']}).decision == 'ask'
    with raises(ValueError):
        InterviewResult.model_validate({'status': 'passed', 'summary': 'x', 'decision': 'ask'})
    with raises(ValueError):
        InterviewResult.model_validate({'status': 'passed', 'summary': 'x', 'decision': 'ready'})


def test_generated_package_is_accepted_by_the_runner(tmp_path):
    from maworkflow.team.runner import Team
    built = render.render(_spec(), tmp_path/'team')
    config = json.loads((built/'config.json').read_text())
    public = tmp_path/'public'
    public.mkdir()
    (public/'events.parquet').write_text('stub')
    config.update(root=str(tmp_path/'run'), public=str(public), skills=str(built/'roles'),
                  phase_instructions=str(built/'phase.json'))
    team = Team(config)
    assert '验收条目' in team.instructions[('manager', 'intake')]
    assert (team.skills_dir/'researcher'/'SKILL.md').is_file()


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
