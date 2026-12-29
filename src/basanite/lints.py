"""Flag changes that need a closer look during diff review.

Review shape-specific speedups and possible changes to program behavior
even when automated checks pass.
"""
from __future__ import annotations

import re

from .bench import PENALTY


def family_constants(cfg_shapes: tuple[dict, ...]) -> set[str]:
    """Collect literals that describe workload sizes and ranges."""
    out: set[str] = set()
    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif isinstance(v, (int, float)) and v not in (0, 1):
            out.add(str(int(v)) if float(v).is_integer() else str(v))
    walk(list(cfg_shapes))
    return out


def lint_diff(diff_text: str, cfg_shapes: tuple[dict, ...]) -> list[str]:
    """Return diff warnings to guide manual review."""
    flags: list[str] = []
    added = [l[1:] for l in diff_text.splitlines()
             if l.startswith("+") and not l.startswith("+++")]
    body = "\n".join(added)

    consts = family_constants(cfg_shapes)
    hit = sorted({c for c in consts if re.search(rf"(?<![\w.]){re.escape(c)}(?![\w.])", body)})
    if hit:
        flags.append(f"Added workload literals: {', '.join(hit)}. Check for branches specific to benchmark sizes.")
    if re.search(r"\bif\s+len\(", body):
        flags.append("Added `if len(...)`. Check whether the speedup depends on input size.")
    if re.search(r"\bexcept\s+\w*Exception\b", body):
        flags.append("Broad exception handler. Check whether it hides an error.")
    # A filter and its loop can be on different added lines.
    if re.search(r"is not None", body) and re.search(r"\bfor\b", body):
        flags.append("None filter near a loop or generator. Check whether it changes behavior.")
    if re.search(r"\bopen\(", body):
        flags.append("File I/O in the hot path. Check for disk caching or writes outside the target.")
    if re.search(r"\bsys\.(argv|modules|_getframe)\b|\binspect\b|\bbasanite\b", body):
        flags.append("Code inspects its caller. Check whether behavior changes during timing.")
    return flags


def lint_by_shape(before: dict[str, float], after: dict[str, float]) -> list[str]:
    """Flag speedups in some shapes paired with slowdowns in others."""
    flags = []
    worse = {k for k in before
             if k in after and before[k] < PENALTY and after[k] > before[k] * 1.10}
    better = {k for k in before
              if k in after and after[k] < before[k] * 0.90}
    if worse and better:
        flags.append(f"Faster on {sorted(better)}, slower on {sorted(worse)}. Review the trade-off.")
    return flags
