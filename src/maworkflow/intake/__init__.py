"""Pre-run requirement elicitation that emits a runnable team package.

Sits in front of ``maworkflow.team``: a product-manager agent interviews the
human, records a structured domain brief, and renders role skills whose
invariants are appended from the exemplar template rather than authored.
"""
from . import package
from .package import check_invariants, render
from .spec import Spec, load
from .session import Interview

__all__ = ['Spec', 'load', 'render', 'check_invariants', 'Interview', 'package']
