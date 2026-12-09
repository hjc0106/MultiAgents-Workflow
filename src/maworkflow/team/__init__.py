"""Isolated native three-role collaboration. Runtime performs no semantic review."""
import sys

from maworkflow.coordination import requirements

sys.modules[f"{__name__}.requirements"] = requirements

from .runner import run
