"""Run a command, stream its output live, and keep a copy of stderr.

The command is started with :class:`subprocess.Popen` from an argument list (never through a
shell), so it behaves the same on Windows, macOS and Linux. stdout is inherited unchanged. stderr
is read by a background thread that writes every chunk to the real stderr immediately (the user
sees output as usual) and keeps a capped copy for capture.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import BinaryIO

__all__ = ["CaptureResult", "CommandNotFoundError", "run_and_capture"]


class CommandNotFoundError(Exception):
    """Raised when the executable of the command can't be found."""


@dataclass(frozen=True)
class CaptureResult:
    """Outcome of running a command.

    Attributes:
        exit_code: The command's exit code.
        stderr: Captured stderr, decoded as UTF-8 (invalid bytes replaced), capped.
        truncated: True if stderr was longer than the cap (the *end* is kept).
    """

    exit_code: int
    stderr: str
    truncated: bool = False


def _pump(src: BinaryIO, sink: BinaryIO | None, buf: bytearray, cap: int, flag: list[bool]) -> None:
    while True:
        chunk = src.read1(65536) if hasattr(src, "read1") else src.read(65536)
        if not chunk:
            break
        if sink is not None:
            try:
                sink.write(chunk)
                sink.flush()
            except (OSError, ValueError):
                pass
        buf.extend(chunk)
        if len(buf) > cap:
            # Keep the tail: the actual exception is printed last.
            del buf[: len(buf) - cap]
            flag[0] = True


def _resolve_executable(cmd: Sequence[str]) -> list[str]:
    args = list(cmd)
    found = shutil.which(args[0])
    if found is None and not os.path.exists(args[0]):
        hint = ""
        if os.name == "nt":
            hint = " Shell builtins (dir, echo, ...) need a shell: steb run -- cmd /c <command>."
        raise CommandNotFoundError(f"command not found: {args[0]}.{hint}")
    if found is not None:
        args[0] = found  # resolves .cmd / .bat shims on Windows (npm, npx, ...)
    return args


def run_and_capture(
    cmd: Sequence[str],
    *,
    cwd: str | None = None,
    max_bytes: int = 200_000,
    echo: bool = True,
    env: dict[str, str] | None = None,
) -> CaptureResult:
    """Run ``cmd``, stream its stderr through, and return its exit code and stderr.

    Args:
        cmd: The command as an argument list (``["python", "app.py"]``).
        cwd: Working directory for the command.
        max_bytes: Maximum stderr bytes kept (the tail is kept).
        echo: Forward stderr to this process's stderr while it runs.
        env: Environment for the child (defaults to the current environment).

    Returns:
        The :class:`CaptureResult`.

    Raises:
        CommandNotFoundError: If the executable doesn't exist.
        ValueError: If ``cmd`` is empty.
    """
    if not cmd:
        raise ValueError("no command given")
    args = _resolve_executable(cmd)
    child_env = dict(os.environ if env is None else env)
    # Make Python children flush stderr promptly and emit UTF-8 regardless of the console code page.
    child_env.setdefault("PYTHONUNBUFFERED", "1")
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.Popen(args, cwd=cwd, stderr=subprocess.PIPE, env=child_env)
    except FileNotFoundError as exc:
        raise CommandNotFoundError(f"command not found: {cmd[0]}") from exc
    assert proc.stderr is not None
    buf = bytearray()
    truncated = [False]
    sink = sys.stderr.buffer if echo and hasattr(sys.stderr, "buffer") else None
    thread = threading.Thread(
        target=_pump, args=(proc.stderr, sink, buf, max_bytes, truncated), daemon=True
    )
    thread.start()
    try:
        code = proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        code = proc.wait()
    thread.join(timeout=5)
    text = bytes(buf).decode("utf-8", errors="replace")
    return CaptureResult(exit_code=code, stderr=text, truncated=truncated[0])
