"""Version awareness: compare the package versions of a query with those of a record.

A fix recorded under pandas 1.x may be wrong under pandas 2.x. When both the query and a record
know the version of a package involved in the error, the *major* versions are compared (for
``0.x`` packages the minor version too, since ``0.y`` bumps are breaking by semver convention).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

__all__ = ["VersionCheck", "compare_versions", "release_key"]

Compat = Literal["match", "mismatch", "unknown"]


def release_key(version: str) -> tuple[int, ...]:
    """The compatibility-relevant prefix of a version string.

    Args:
        version: A version like ``2.2.3``, ``0.13.1`` or ``1.26.4rc1``.

    Returns:
        ``(major,)``, or ``(0, minor)`` for 0.x versions; ``()`` if unparseable.
    """
    nums = [int(x) for x in re.findall(r"\d+", version)[:2]]
    if not nums:
        return ()
    if nums[0] == 0 and len(nums) > 1:
        return (0, nums[1])
    return (nums[0],)


@dataclass(frozen=True)
class VersionCheck:
    """Result of comparing query and record package versions.

    Attributes:
        status: ``match`` if every shared package has a compatible version, ``mismatch`` if any
            differs, ``unknown`` if no package is known on both sides.
        details: Human-readable notes per shared package, e.g. ``pandas: record 1.5.3 vs 2.2.0``.
    """

    status: Compat = "unknown"
    details: list[str] = field(default_factory=list)


def compare_versions(query: dict[str, str], record: dict[str, str]) -> VersionCheck:
    """Compare two package -> version mappings.

    Args:
        query: Versions in the user's current environment.
        record: Versions recorded with the stored error.

    Returns:
        The :class:`VersionCheck`.
    """
    q = {k.lower(): v for k, v in query.items()}
    r = {k.lower(): v for k, v in record.items()}
    shared = sorted(set(q) & set(r))
    if not shared:
        return VersionCheck()
    details: list[str] = []
    status: Compat = "match"
    for pkg in shared:
        if release_key(q[pkg]) != release_key(r[pkg]):
            status = "mismatch"
            details.append(f"{pkg}: record {r[pkg]} vs yours {q[pkg]}")
        else:
            details.append(f"{pkg}: {r[pkg]} (compatible with {q[pkg]})")
    return VersionCheck(status, details)
