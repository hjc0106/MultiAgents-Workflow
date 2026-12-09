"""Composition tests: configurable skills, phase instructions and domain backend.

Runs under pytest or directly with ``python tests/test_composition.py``.
"""
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

try:
    from pytest import raises
except ImportError:  # standalone runner
    @contextmanager
    def raises(exc):
        try:
            yield
        except exc:
            return
        raise AssertionError(f'{exc.__name__} was not raised')

from maworkflow.team.runner import (BUILTIN_SKILLS, ROLES, Team, resolve_instructions,
                                     resolve_skills)
from maworkflow.team.scheduling import PHASE_INSTRUCTIONS

TEMPLATE = Path(__file__).resolve().parents[1]/'src'/'maworkflow'/'intake'/'templates'/'generic-team'


def _config(tmp_path, name='run', **overrides):
    public = tmp_path/('public-'+name)
    public.mkdir(exist_ok=True)
    (public/'input.txt').write_text('input')
    config = json.loads((TEMPLATE/'config.json').read_text())
    config.update(root=str(tmp_path/name), public=str(public), wall_seconds=60,
                  skills=str(TEMPLATE/'roles'),
                  phase_instructions=str(TEMPLATE/'phase.json'))
    config.update(overrides)
    return config


def test_builtin_skills_are_the_default():
    assert resolve_skills({}) == BUILTIN_SKILLS


def test_template_skills_resolve():
    root = resolve_skills({'skills': str(TEMPLATE/'roles')})
    assert root == (TEMPLATE/'roles').resolve()
    for role in ROLES:
        assert (root/role/'SKILL.md').is_file()
    assert (root/'shared'/'scripts'/'constraints.py').is_file()


def test_missing_skill_directory_rejected(tmp_path):
    with raises(ValueError):
        resolve_skills({'skills': str(tmp_path)})


def test_template_covers_every_phase_key():
    table = resolve_instructions({'phase_instructions': str(TEMPLATE/'phase.json')})
    missing = set(PHASE_INSTRUCTIONS) - set(table)
    assert not missing, missing
    assert all(isinstance(table[key], str) and table[key].strip() for key in table)


def test_invalid_phase_entry_rejected(tmp_path):
    path = tmp_path/'bad.json'
    path.write_text(json.dumps({'not-a-role:intake': 'x'}), encoding='utf-8')
    with raises(ValueError):
        resolve_instructions({'phase_instructions': str(path)})


def test_non_string_phase_text_rejected(tmp_path):
    path = tmp_path/'bad.json'
    path.write_text(json.dumps({'manager:intake': 5}), encoding='utf-8')
    with raises(ValueError):
        resolve_instructions({'phase_instructions': str(path)})


def test_domain_disabled_accepts_no_structured_record(tmp_path):
    team = Team(_config(tmp_path, domain_model=False))
    assert team.domain.status(team.root, None) == {'status': 'disabled'}
    team.domain.submit(team.root, 'researcher', {}, None)
    with raises(ValueError):
        team.domain.submit(team.root, 'researcher', {'scene_graph': {}}, None)


def test_omitted_domain_model_defaults_to_disabled(tmp_path):
    config = _config(tmp_path)
    config.pop('domain_model')
    team = Team(config)
    assert team.domain.status(team.root, None) == {'status': 'disabled'}


def test_unknown_domain_model_rejected(tmp_path):
    with raises(ValueError):
        Team(_config(tmp_path, domain_model='something-else'))


def test_team_uses_template_skills_and_instructions(tmp_path):
    team = Team(_config(tmp_path))
    assert team.skills_dir == (TEMPLATE/'roles').resolve()
    assert '验收条目' in team.instructions[('manager', 'intake')]
    assert team.instructions[('engineer', 'work')] != PHASE_INSTRUCTIONS[('engineer', 'work')]


def test_phase_protocol_uses_overrides():
    from maworkflow.team.scheduling import phase_protocol
    text = phase_protocol('manager', 'intake:1', {('manager', 'intake'): 'CUSTOM'})
    assert 'CUSTOM' in text


def _main():
    import inspect
    failures = 0
    for name, function in sorted(globals().items()):
        if not name.startswith('test_') or not callable(function):
            continue
        arguments = inspect.signature(function).parameters
        try:
            if arguments:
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
