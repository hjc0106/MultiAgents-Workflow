"""Structured domain brief produced by the product-manager interview.

The PM never writes SKILL.md directly. It fills this schema; the renderer
combines it with the invariant blocks, which the PM cannot alter.
"""
from typing import Literal

from pydantic import BaseModel, Field, model_validator

ROLE_NAMES = ('manager', 'engineer', 'researcher')


class RoleSpec(BaseModel):
    owns: str = Field(min_length=1, description='This role defines/does/proves what')
    cannot: str = Field(min_length=1, description='What this role is forbidden to do')
    domain_checks: list[str] = Field(min_length=1,
                                     description='Concrete, observable checks this role runs')


class DialogueTurn(BaseModel):
    question: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    resolution: str = ''


class Resolution(BaseModel):
    """How one open question was settled before the team was allowed to run."""
    question: str = Field(min_length=1)
    answer: str = ''
    status: Literal['answered', 'accepted_default', 'unresolved']


class Spec(BaseModel):
    task: str = Field(min_length=1)
    deliverable: str = Field(min_length=1)
    inputs: list[str] = Field(default_factory=list)
    observable_evidence: list[str] = Field(min_length=1)
    acceptance_shape: list[str] = Field(min_length=1)
    cheating_patterns: list[str] = Field(min_length=1)
    failure_modes: list[str] = Field(default_factory=list)
    roles: dict[str, RoleSpec]
    dialogue: list[DialogueTurn] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    resolutions: list[Resolution] = Field(default_factory=list)
    wall_seconds: int = Field(default=3600, gt=0)

    @model_validator(mode='after')
    def _roles_complete(self):
        missing = [name for name in ROLE_NAMES if name not in self.roles]
        extra = [name for name in self.roles if name not in ROLE_NAMES]
        if missing or extra:
            raise ValueError(f'roles must be exactly {ROLE_NAMES}; missing={missing} extra={extra}')
        return self

    def unresolved_questions(self):
        """Open questions that were neither answered nor explicitly accepted."""
        settled = {r.question.strip() for r in self.resolutions if r.status != 'unresolved'}
        return [q for q in self.open_questions if q.strip() not in settled]

    def settled(self):
        return [r for r in self.resolutions if r.status != 'unresolved']


def load(path):
    import json
    from pathlib import Path
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    return Spec.model_validate(data)


class InterviewResult(BaseModel):
    """What the PM returns on every turn."""
    status: Literal['passed', 'failed']
    summary: str = Field(min_length=1)
    decision: Literal['ask', 'ready', 'blocked']
    questions: list[str] = Field(default_factory=list)
    spec_path: str | None = None

    @model_validator(mode='after')
    def _consistent(self):
        if self.decision == 'ask' and not self.questions:
            raise ValueError('decision=ask requires at least one question')
        if self.decision == 'ready' and not self.spec_path:
            raise ValueError('decision=ready requires spec_path')
        return self
