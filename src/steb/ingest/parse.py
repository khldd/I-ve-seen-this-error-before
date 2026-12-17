"""Parse raw error output into a structured :class:`ParsedError`.

Supported formats, tried in order:

1. **Python tracebacks** (``Traceback (most recent call last):``), including chained exceptions
   and ``SyntaxError`` blocks. The *last* traceback block is the one that is reported.
2. **pytest** short tracebacks (``E   KeyError: 'x'`` lines and ``file.py:12: KeyError``).
3. **Node.js** stack traces (``TypeError: msg`` followed by ``at fn (file:line:col)`` frames).
4. **Generic** fallback: the last line that looks like ``SomethingError: message`` (or
   ``error: ...`` / ``panic: ...``), else the last non-empty line.

Frames are always ordered outermost -> innermost (Python's order; Node's is reversed) and are
classified as *user* frames or *library* frames (site-packages, stdlib, node_modules, ...).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = ["Frame", "ParsedError", "parse_error"]


@dataclass(frozen=True)
class Frame:
    """One stack frame.

    Attributes:
        file: File path as printed in the trace (already redacted).
        line: Line number, if printed.
        function: Function name, if printed.
        code: Source line shown under the frame, if any.
        is_library: True for third-party / standard-library / runtime frames.
        package: Top-level package of a library frame (``pandas``, ``stdlib:json``,
            ``node:internal``); ``None`` for user frames.
    """

    file: str
    line: int | None = None
    function: str | None = None
    code: str | None = None
    is_library: bool = False
    package: str | None = None


@dataclass(frozen=True)
class ParsedError:
    """Structured view of an error.

    Attributes:
        language: ``python``, ``javascript`` or ``unknown``.
        exception_type: Exception class name (``KeyError``, ``pandas.errors.ParserError``); empty
            when nothing recognizable was found.
        message: Exception message (may span several lines).
        frames: Stack frames, outermost first.
        chain: Exception types of earlier exceptions in a chained traceback, oldest first.
        raw: The text that was parsed.
    """

    language: str
    exception_type: str
    message: str
    frames: list[Frame] = field(default_factory=list)
    chain: list[str] = field(default_factory=list)
    raw: str = ""

    @property
    def user_frames(self) -> list[Frame]:
        """Frames that belong to the user's own code."""
        return [f for f in self.frames if not f.is_library]

    @property
    def library_frames(self) -> list[Frame]:
        """Frames inside libraries, the standard library or the runtime."""
        return [f for f in self.frames if f.is_library]

    @property
    def innermost_library_frame(self) -> Frame | None:
        """The library frame closest to where the error was raised, if any."""
        libs = self.library_frames
        return libs[-1] if libs else None

    @property
    def libraries(self) -> list[str]:
        """Distinct third-party packages seen in library frames (stdlib/runtime excluded)."""
        seen: dict[str, None] = {}
        for f in self.library_frames:
            if f.package and ":" not in f.package:
                seen.setdefault(f.package, None)
        return list(seen)

    @property
    def headline(self) -> str:
        """``ExceptionType: first line of message`` (or just the message)."""
        first = self.message.strip().splitlines()[0] if self.message.strip() else ""
        if self.exception_type and first:
            return f"{self.exception_type}: {first}"
        return self.exception_type or first


# ----------------------------------------------------------------------------- python

_PY_TB_START = re.compile(r"^Traceback \(most recent call last\):\s*$", re.MULTILINE)
_PY_CHAIN_SEP = re.compile(
    r"^(?:During handling of the above exception, another exception occurred:"
    r"|The above exception was the direct cause of the following exception:)\s*$",
    re.MULTILINE,
)
_PY_FRAME = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>.+))?\s*$')
_PY_EXC_LINE = re.compile(r"^(?P<type>[A-Za-z_][\w.]*)(?::\s?(?P<msg>.*))?$")
_MARKER_LINE = re.compile(r"^\s*[\^~\s]+$")

_SITE_PACKAGES = re.compile(r"(?i)[\\/](?:site|dist)-packages[\\/](?P<rest>.+)$")
_PY_STDLIB = re.compile(
    r"(?i)(?:[\\/]lib[\\/]python\d+(?:\.\d+)?[\\/]|(?:python[\d.]*|cpython-[^\\/]+)[\\/]lib[\\/])"
    r"(?P<rest>.+)$"
)


def _python_frame_kind(path: str) -> tuple[bool, str | None]:
    """Classify a Python frame path as (is_library, package)."""
    if path.startswith("<frozen"):
        name = path.removeprefix("<frozen ").rstrip(">").split(".")[0]
        return True, f"stdlib:{name}"
    m = _SITE_PACKAGES.search(path)
    if m:
        top = re.split(r"[\\/]", m.group("rest"))[0]
        return True, top.removesuffix(".py")
    m = _PY_STDLIB.search(path)
    if m:
        top = re.split(r"[\\/]", m.group("rest"))[0]
        return True, f"stdlib:{top.removesuffix('.py')}"
    return False, None


def _parse_python_block(block: str) -> tuple[list[Frame], str, str]:
    """Parse one traceback block into (frames, exception_type, message)."""
    lines = block.splitlines()
    frames: list[Frame] = []
    i = 0
    exc_start: int | None = None
    while i < len(lines):
        line = lines[i]
        m = _PY_FRAME.match(line)
        if m:
            code: str | None = None
            j = i + 1
            # The code line(s) are indented under the frame; skip ^^^ / ~~~ markers.
            while j < len(lines) and lines[j].startswith("    ") and not _PY_FRAME.match(lines[j]):
                if code is None and not _MARKER_LINE.match(lines[j]):
                    code = lines[j].strip()
                j += 1
            is_lib, pkg = _python_frame_kind(m.group("file"))
            frames.append(
                Frame(
                    file=m.group("file"),
                    line=int(m.group("line")),
                    function=(m.group("func") or "").strip() or None,
                    code=code,
                    is_library=is_lib,
                    package=pkg,
                )
            )
            i = j
            continue
        if (
            frames
            and line
            and not line[0].isspace()
            and not line.startswith("Traceback")
            and _PY_EXC_LINE.match(line)
        ):
            exc_start = i
            break
        i += 1
    if exc_start is None:
        # Fall back to the last non-empty, non-indented line.
        tail = [ln for ln in lines if ln.strip() and not ln[0].isspace()]
        if not tail:
            return frames, "", ""
        exc_start = lines.index(tail[-1])
    m = _PY_EXC_LINE.match(lines[exc_start]) or _PY_EXC_LINE.match("")
    exc_type = m.group("type") if m else ""
    msg_lines = [(m.group("msg") or "") if m else lines[exc_start]]
    for extra in lines[exc_start + 1 :]:
        if not extra.strip():
            break
        msg_lines.append(extra)
    return frames, exc_type, "\n".join(msg_lines).strip()


def _parse_python(text: str) -> ParsedError | None:
    starts = [m.start() for m in _PY_TB_START.finditer(text)]
    syntax = re.search(r"^\s*File \"[^\"]+\", line \d+\s*$", text, re.MULTILINE)
    if not starts and not syntax:
        return None
    if starts:
        tail = text[starts[-1] :]
        # Earlier blocks of a chain (only those right before the last block).
        chain: list[str] = []
        if len(starts) > 1 and _PY_CHAIN_SEP.search(text[: starts[-1]]):
            for k in range(len(starts) - 1):
                _, prev_type, _ = _parse_python_block(text[starts[k] : starts[k + 1]])
                if prev_type:
                    chain.append(prev_type)
    else:
        # SyntaxError printed without a "Traceback" header.
        assert syntax is not None
        tail = text[syntax.start() :]
        chain = []
    frames, exc_type, msg = _parse_python_block(tail)
    if not exc_type and not frames:
        return None
    return ParsedError("python", exc_type, msg, frames, chain, text)


# ----------------------------------------------------------------------------- pytest

_PYTEST_E = re.compile(
    r"^E\s+(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Failure))"
    r"(?::\s?(?P<msg>.*))?$",
    re.MULTILINE,
)
_PYTEST_LOC = re.compile(
    r"^(?P<file>[^\s:][^:\n]*\.py):(?P<line>\d+): (?P<type>[\w.]+)\s*$", re.MULTILINE
)


def _parse_pytest(text: str) -> ParsedError | None:
    e_lines = list(_PYTEST_E.finditer(text))
    if not e_lines:
        return None
    first = e_lines[0]
    frames = []
    for m in _PYTEST_LOC.finditer(text):
        is_lib, pkg = _python_frame_kind(m.group("file"))
        frames.append(Frame(m.group("file"), int(m.group("line")), None, None, is_lib, pkg))
    return ParsedError(
        "python", first.group("type"), (first.group("msg") or "").strip(), frames, [], text
    )


# ----------------------------------------------------------------------------- node

_NODE_FRAME = re.compile(
    r"^\s+at (?:(?P<func>.+?) \()?(?P<file>[^()\s][^()]*?):(?P<line>\d+):(?P<col>\d+)\)?\s*$"
)
_NODE_EXC = re.compile(
    r"^(?:Uncaught )?(?P<type>[A-Z]\w*(?:Error|Exception)|Error)(?: \[(?P<code>[A-Z0-9_]+)\])?"
    r": (?P<msg>.*)$"
)


def _node_frame_kind(path: str) -> tuple[bool, str | None]:
    if path.startswith("node:") or path.startswith("internal/"):
        return True, "node:internal"
    m = re.search(r"[\\/]node_modules[\\/](?P<rest>.+)$", path)
    if m:
        parts = re.split(r"[\\/]", m.group("rest"))
        name = "/".join(parts[:2]) if parts[0].startswith("@") else parts[0]
        return True, name
    return False, None


def _parse_node(text: str) -> ParsedError | None:
    lines = text.splitlines()
    for idx in range(len(lines) - 1, -1, -1):
        m = _NODE_EXC.match(lines[idx].strip())
        if not m:
            continue
        frames: list[Frame] = []
        for line in lines[idx + 1 :]:
            fm = _NODE_FRAME.match(line)
            if not fm:
                if frames:
                    break
                continue
            is_lib, pkg = _node_frame_kind(fm.group("file"))
            frames.append(
                Frame(fm.group("file"), int(fm.group("line")), fm.group("func"), None, is_lib, pkg)
            )
        if not frames:
            continue
        frames.reverse()  # Node prints innermost first.
        exc_type = m.group("type") + (f" [{m.group('code')}]" if m.group("code") else "")
        return ParsedError("javascript", exc_type, m.group("msg").strip(), frames, [], text)
    return None


# ----------------------------------------------------------------------------- generic

_GENERIC_EXC = re.compile(r"\b(?P<type>[A-Z][\w.]*(?:Error|Exception))\b:?\s*(?P<msg>.*)$")
_GENERIC_ERR = re.compile(
    r"^\s*(?P<type>error(?:\[\w+\])?|panic|fatal error|fatal|ERROR|FATAL)\s*:\s*(?P<msg>.+)$"
)


def _parse_generic(text: str) -> ParsedError:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for line in reversed(lines):
        m = _GENERIC_EXC.search(line) or _GENERIC_ERR.match(line)
        if m:
            return ParsedError("unknown", m.group("type"), m.group("msg").strip(), [], [], text)
    last = lines[-1].strip() if lines else ""
    return ParsedError("unknown", "", last, [], [], text)


def parse_error(text: str) -> ParsedError:
    """Parse error output into a :class:`ParsedError`.

    Args:
        text: Raw (preferably already redacted) stderr or pasted error text.

    Returns:
        The parsed error. Never raises; unrecognized text yields a generic result whose
        ``exception_type`` may be empty.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for parser in (_parse_python, _parse_pytest, _parse_node):
        parsed = parser(text)
        if parsed is not None:
            return parsed
    return _parse_generic(text)
