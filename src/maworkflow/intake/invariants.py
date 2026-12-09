"""Canonical invariant blocks, extracted from the generic team templates.

The generic team is the single source of truth: whatever its role skills
declare under ``## 不变量`` is exactly what every generated skill receives.
Keeping one source means a strengthened rule cannot silently drift between
the hand-written exemplar and generated packages.
"""
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent/'templates'/'generic-team'
HEADING = '## 不变量'


def block(role, template=None):
    path = Path(template or TEMPLATE)/'roles'/role/'SKILL.md'
    text = path.read_text(encoding='utf-8')
    start = text.find('\n'+HEADING)
    if start < 0:
        raise ValueError(f'{path} declares no "{HEADING}" section')
    section = text[start:].strip()
    items = [line for line in section.splitlines() if line.strip().startswith(tuple(f'{n}.' for n in range(1, 10)))]
    if len(items) < 3:
        raise ValueError(f'{path}: "{HEADING}" needs at least three numbered items')
    return section


def all_blocks(template=None):
    return {role: block(role, template) for role in ('manager', 'engineer', 'researcher')}
