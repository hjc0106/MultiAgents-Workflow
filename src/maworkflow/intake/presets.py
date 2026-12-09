"""Live-analytics preset: domain skills plus the four executable checks.

A presets maps a domain name to a roles/ template and an optional tools/
directory. Rendering a spec against a preset keeps the invariant blocks coming
from the exemplar, and copies the preset's tools into the output package.
"""
import json
import shutil
from pathlib import Path

from . import invariants, package
from .spec import Spec

PRESETS = Path(__file__).resolve().parent/'templates'


def available():
    """Preset directory names. A preset may supply roles/, tools/, or both."""
    names = []
    for path in sorted(PRESETS.iterdir()):
        if not path.is_dir():
            continue
        if (path/'roles').is_dir() or (path/'tools').is_dir():
            names.append(path.name)
    return names


def resolve(name):
    """Return (template_root, tools_directory_or_None) for a preset name.

    ``template_root`` must contain ``roles/``; it is what ``package.render``
    copies from. A preset without its own ``roles/`` inherits the exemplar.
    """
    if name in ('generic-team', 'generic', None):
        root = PRESETS/'generic-team'
        if not (root/'roles').is_dir():
            raise ValueError(f'preset {name!r} has no roles/ directory')
        return root, None
    root = PRESETS/name
    if not root.is_dir():
        raise ValueError(f'unknown preset {name!r}; available: {", ".join(available())}')
    roles_root = root if (root/'roles').is_dir() else PRESETS/'generic-team'
    tools = root/'tools' if (root/'tools').is_dir() else None
    return roles_root, tools


def render(spec, destination, preset='generic-team'):
    """Render a package, copying the preset's tools and wiring config.tools."""
    root, tools = resolve(preset)
    built = package.render(spec, destination, template=root)
    if tools:
        shutil.copytree(tools, built/'tools')
        config_path = built/'config.json'
        config = json.loads(config_path.read_text())
        config['tools'] = 'tools'
        config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False)+'\n')
    problems = package.check_invariants(built)
    if problems:
        raise RuntimeError('rendered package weakened invariants: '+'; '.join(problems))
    return built
