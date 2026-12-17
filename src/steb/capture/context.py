"""Collect the context of a captured error: git state, project, OS, language, package versions.

Everything here is best effort and fails soft: outside a git repository, without ``git`` on the
PATH, or with an unreadable site-packages directory, the corresponding fields are simply empty.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import shlex
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from steb.ingest.parse import ParsedError
from steb.store.models import CaptureContext

__all__ = [
    "collect_context",
    "git_info",
    "guess_language",
    "package_versions",
    "command_string",
    "git_diff_for_commit",
    "resolve_commit",
]

_GIT_TIMEOUT = 5


def _git(args: Sequence[str], cwd: str | Path) -> str | None:
    """Run a git command, returning stripped stdout or ``None`` on any failure."""
    try:
        out = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip()


def git_info(cwd: str | Path) -> dict[str, str | bool | None]:
    """Return the git root, branch, commit and dirty flag for ``cwd``.

    Args:
        cwd: Directory to inspect.

    Returns:
        Dict with keys ``root``, ``branch``, ``commit``, ``dirty``; values are ``None`` outside
        a repository.
    """
    root = _git(["rev-parse", "--show-toplevel"], cwd)
    if root is None:
        return {"root": None, "branch": None, "commit": None, "dirty": None}
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    commit = _git(["rev-parse", "HEAD"], cwd)  # None in a repo without commits
    status = _git(["status", "--porcelain", "--untracked-files=no"], cwd)
    return {
        "root": root,
        "branch": branch if branch != "HEAD" else None,
        "commit": commit,
        "dirty": bool(status) if status is not None else None,
    }


def resolve_commit(ref: str, cwd: str | Path) -> str | None:
    """Resolve a commit-ish (``HEAD``, a short sha, a branch) to a full sha.

    Args:
        ref: The reference.
        cwd: Directory inside the repository.

    Returns:
        The full sha, or ``None`` if it can't be resolved.
    """
    return _git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd)


def git_diff_for_commit(sha: str, cwd: str | Path, max_bytes: int) -> str | None:
    """Return the patch of a commit (``git show``), truncated to ``max_bytes``.

    Args:
        sha: Commit sha.
        cwd: Directory inside the repository.
        max_bytes: Maximum size of the returned text.

    Returns:
        The patch text (not yet redacted), or ``None`` if git fails.
    """
    diff = _git(["show", "--format=%H%n%s%n%n%b", "--patch", "--no-color", sha], cwd)
    if diff is None:
        return None
    if len(diff.encode("utf-8")) > max_bytes:
        diff = diff.encode("utf-8")[:max_bytes].decode("utf-8", "ignore") + "\n[... truncated]"
    return diff


_PY_HINTS = ("python", "python3", "py", "pytest", "pip", "uv", "poetry", "jupyter", "ipython")
_JS_HINTS = (
    "node",
    "npm",
    "npx",
    "yarn",
    "pnpm",
    "bun",
    "deno",
    "jest",
    "vitest",
    "tsx",
    "ts-node",
)


def guess_language(cmd: Sequence[str]) -> str:
    """Guess the language of a command from its executable and arguments.

    Args:
        cmd: The command as an argument list.

    Returns:
        ``python``, ``javascript`` or ``unknown``.
    """
    for arg in cmd[:3]:
        name = Path(arg).name.lower()
        name = re.sub(r"(\.exe|\.cmd|\.bat)$", "", name)
        name = re.sub(r"\d+(\.\d+)*$", "", name)  # python3.12 -> python
        if name in _PY_HINTS or arg.endswith(".py"):
            return "python"
        if name in _JS_HINTS or arg.endswith((".js", ".mjs", ".cjs", ".ts")):
            return "javascript"
    return "unknown"


_DIST_INFO = re.compile(r"^(?P<name>.+?)-(?P<version>[^-]+?)\.(?:dist-info|egg-info)$")
_SITE_DIR = re.compile(r"(?i)^(?P<site>.*[\\/](?:site|dist)-packages)[\\/](?P<top>[^\\/]+)")
_NODE_PKG = re.compile(
    r"(?i)^(?P<nm>.*[\\/]node_modules)[\\/](?P<name>@[^\\/]+[\\/][^\\/]+|[^\\/]+)"
)


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _python_versions(site: Path, wanted: set[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        entries = list(site.iterdir())
    except OSError:
        return found
    for entry in entries:
        m = _DIST_INFO.match(entry.name)
        if not m:
            continue
        dist, version = m.group("name"), m.group("version")
        names = {_canonical(dist)}
        top_level = entry / "top_level.txt"
        if top_level.is_file():
            with contextlib.suppress(OSError):
                names |= {_canonical(t) for t in top_level.read_text("utf-8").split()}
        for top in wanted:
            if _canonical(top) in names and top not in found:
                found[top] = version
    return found


def package_versions(parsed: ParsedError) -> dict[str, str]:
    """Find the installed versions of the libraries that appear in an error's frames.

    For Python frames inside ``site-packages`` the matching ``*.dist-info`` directory sitting
    next to the package is read; for Node frames inside ``node_modules`` the package's
    ``package.json``. No subprocess is started and nothing is guessed: libraries whose metadata
    can't be found are left out. Paths must be real (unredacted) paths for this to work, so call
    it on the parse of the *raw* text and only store the resulting versions.

    Args:
        parsed: Parsed error with library frames.

    Returns:
        Mapping from package name to version.
    """
    py_sites: dict[str, set[str]] = {}
    versions: dict[str, str] = {}
    for frame in parsed.library_frames:
        m = _SITE_DIR.match(frame.file)
        if m and frame.package:
            py_sites.setdefault(m.group("site"), set()).add(frame.package)
            continue
        n = _NODE_PKG.match(frame.file)
        if n:
            name = n.group("name").replace("\\", "/")
            pkg_json = Path(n.group("nm")) / n.group("name") / "package.json"
            try:
                data = json.loads(pkg_json.read_text("utf-8"))
                versions.setdefault(name, str(data.get("version", "")))
            except (OSError, ValueError):
                pass
    for site, wanted in py_sites.items():
        versions.update(_python_versions(Path(site), wanted))
    return {k: v for k, v in versions.items() if v}


def command_string(cmd: Sequence[str]) -> str:
    """Render an argument list as a single command line for display and storage.

    Args:
        cmd: Argument list.

    Returns:
        The command line, quoted for the current platform.
    """
    if os.name == "nt":
        return subprocess.list2cmdline(list(cmd))
    return shlex.join(cmd)


def collect_context(cmd: Sequence[str], cwd: str | Path | None = None) -> CaptureContext:
    """Collect the context of a command run.

    Package versions and the exit code are filled in later by the caller, once the error has
    been parsed and the command has finished.

    Args:
        cmd: The command as an argument list.
        cwd: Working directory (defaults to the current directory).

    Returns:
        A partially filled :class:`CaptureContext` (timestamp not set).
    """
    cwd_path = Path(cwd or os.getcwd()).resolve()
    git = git_info(cwd_path)
    root = git["root"]
    project = Path(str(root)).name if root else cwd_path.name
    return CaptureContext(
        command=command_string(cmd),
        cwd=str(cwd_path),
        project=project,
        git_root=str(root) if root else None,
        git_branch=git["branch"] if isinstance(git["branch"], str) else None,
        git_commit=git["commit"] if isinstance(git["commit"], str) else None,
        git_dirty=git["dirty"] if isinstance(git["dirty"], bool) else None,
        os=f"{platform.system()} {platform.release()}".strip(),
        python_version=platform.python_version(),
        language=guess_language(cmd),
    )


def interpreter_info() -> str:
    """Describe the interpreter running steb (used in diagnostics).

    Returns:
        ``"CPython 3.12.x (path)"``.
    """
    return f"{platform.python_implementation()} {platform.python_version()} ({sys.executable})"
