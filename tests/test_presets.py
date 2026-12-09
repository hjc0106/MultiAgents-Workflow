"""Preset packaging tests: tools are copied and wired, invariants stay fixed.

Runs under pytest or directly with ``python tests/test_presets.py``.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tests'))

from test_intake import _spec  # noqa: E402

from maworkflow.intake import check_invariants, presets  # noqa: E402


def test_available_lists_both_presets():
    assert {'generic-team', 'live-analytics'} <= set(presets.available())


def test_generic_preset_has_no_tools(tmp_path):
    built = presets.render(_spec(), tmp_path/'team', preset='generic-team')
    assert not (built/'tools').exists()
    config = json.loads((built/'config.json').read_text())
    assert 'tools' not in config


def test_live_preset_copies_tools_and_wires_config(tmp_path):
    built = presets.render(_spec(), tmp_path/'team', preset='live-analytics')
    names = {p.name for p in (built/'tools').glob('*.py')}
    assert {'common.py', 'partition_check.py', 'recompute.py',
            'trace_check.py', 'survivorship_check.py'} == names
    assert json.loads((built/'config.json').read_text())['tools'] == 'tools'


def test_live_preset_inherits_role_skills(tmp_path):
    built = presets.render(_spec(), tmp_path/'team', preset='live-analytics')
    for role in ('manager', 'engineer', 'researcher'):
        assert (built/'roles'/role/'SKILL.md').is_file()
    body = (built/'roles'/'researcher'/'SKILL.md').read_text()
    assert '独立重算' in body          # from the spec
    assert '不得修改 /candidate' in body  # from the invariant block


def test_preset_output_still_passes_invariant_check(tmp_path):
    built = presets.render(_spec(), tmp_path/'team', preset='live-analytics')
    assert check_invariants(built) == []


def test_unknown_preset_is_rejected(tmp_path):
    try:
        presets.render(_spec(), tmp_path/'team', preset='no-such-domain')
    except ValueError as exc:
        assert 'unknown preset' in str(exc)
    else:
        raise AssertionError('unknown preset was accepted')


def test_rendered_package_loads_under_the_runner(tmp_path):
    from maworkflow.team.runner import Team
    built = presets.render(_spec(), tmp_path/'team', preset='live-analytics')
    public = tmp_path/'public'
    public.mkdir()
    (public/'events.csv').write_text('a\n1\n')
    config = json.loads((built/'config.json').read_text())
    config.update(root=str(tmp_path/'run'), public=str(public),
                  skills=str(built/'roles'), tools=str(built/'tools'),
                  phase_instructions=str(built/'phase.json'))
    team = Team(config)
    assert team.tools_dir == (built/'tools').resolve()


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
