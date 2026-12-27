"""Shared filesystem path-sandboxing helpers."""

from __future__ import annotations

import os
from collections.abc import Iterable


def is_path_within_roots(path: str, allowed_roots: Iterable[str]) -> bool:
    """Return True iff ``path`` resolves inside at least one root in ``allowed_roots``."""
    if not isinstance(path, str) or not path.strip():
        return False
    roots = list(allowed_roots)
    if not roots:
        return False
    real_path = os.path.normcase(os.path.realpath(path))
    for root in roots:
        norm_root = os.path.normcase(os.path.realpath(root))
        try:
            if os.path.commonpath([real_path, norm_root]) == norm_root:
                return True
        except ValueError:
            continue
    return False
