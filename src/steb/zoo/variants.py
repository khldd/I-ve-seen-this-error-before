"""Variants: the same bug, seen again from somewhere else.

A developer rarely sees an error twice in exactly the same place. A *variant* runs a bug's
script again after changing what is only superficial:

    * the folder it lives in (another machine, another user name, even Windows paths);
    * the line numbers (code was added above);
    * identifier names (functions renamed);
    * the file name.

The script is really executed, so the error text is genuine Python output. Only the folder
part of the file paths is rewritten afterwards, to look like another machine.
"""

import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from steb.zoo.catalog import BugCase

SCRIPT_TIMEOUT_SECONDS = 60
TAIL_LINES = 40
_TRACEBACK_START = "Traceback (most recent call last):"
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_FILE_IN_TRACEBACK = re.compile(r'File "([^"]+)"')


@dataclass(frozen=True, slots=True)
class Variant:
    """A way of changing the circumstances of a bug.

    Attributes:
        name: Short label, used in the dataset to report results per variant.
        root: Folder to show in the file paths instead of the real temporary folder
            (``None`` keeps the real one).
        windows: Show the paths with Windows separators.
        pad: Number of comment lines inserted at the top (shifts every line number).
        filename: Name of the script file.
        rename: Apply the bug's identifier renames.
    """

    name: str
    root: str | None = None
    windows: bool = False
    pad: int = 0
    filename: str = "main.py"
    rename: bool = False


# The memory is built from ORIGINAL. The question set uses VARIANTS.
ORIGINAL = Variant("original")
VARIANTS = (
    Variant("path", root="/home/maria/work/billing"),
    Variant("windows", root="C:\\Users\\Omar\\code\\app", windows=True),
    Variant("lines", pad=37),
    Variant("rename", rename=True),
    Variant("combo", root="/Users/sam/dev/tools", pad=12, filename="app.py", rename=True),
)


def extract_error_text(output: str) -> str:
    """Pick the part of a script's output that describes the failure.

    The last Python traceback when there is one, else the last lines of output (a
    ``SyntaxError`` raised while compiling the script has no traceback header).

    Args:
        output: The merged stdout and stderr of the script.

    Returns:
        The error text a developer would paste into steb.
    """
    clean = _ANSI_ESCAPE.sub("", output)
    index = clean.rfind(_TRACEBACK_START)
    if index != -1:
        return clean[index:].strip()
    return "\n".join(clean.strip().splitlines()[-TAIL_LINES:])


def render_source(case: BugCase, variant: Variant) -> str:
    """Return the buggy script as it looks in this variant.

    Args:
        case: The bug.
        variant: How to change it.

    Returns:
        The source code, with identifiers renamed and padding lines added when asked.
    """
    source = case.buggy_path.read_text(encoding="utf-8")
    if variant.rename:
        for old, new in case.rename.items():
            source = re.sub(rf"\b{re.escape(old)}\b", new, source)
    padding = "# padding line\n" * variant.pad
    return padding + source


def relocate_paths(text: str, real_dir: str, variant: Variant) -> str:
    """Make the file paths of a traceback look like they come from another machine.

    Only paths inside ``real_dir`` are changed; library paths are left alone.

    Args:
        text: The error text.
        real_dir: The temporary folder the script really ran in.
        variant: Gives the folder to show and whether to use Windows separators.

    Returns:
        The error text with the new paths.
    """
    if variant.root is None:
        return text

    canonical_dir = os.path.realpath(real_dir)

    def replace(match: re.Match[str]) -> str:
        path = match.group(1)
        canonical_path = os.path.realpath(path)
        try:
            common_dir = os.path.commonpath((canonical_dir, canonical_path))
        except ValueError:
            return match.group(0)
        if os.path.normcase(common_dir) != os.path.normcase(canonical_dir):
            return match.group(0)
        rest = os.path.relpath(canonical_path, canonical_dir).replace(os.sep, "/")
        if variant.windows:
            return f'File "{variant.root}\\{rest.replace("/", chr(92))}"'
        return f'File "{variant.root}/{rest}"'

    return _FILE_IN_TRACEBACK.sub(replace, text)


def run_script(source: str, filename: str) -> tuple[int, str, str]:
    """Run a script in a fresh temporary folder.

    Args:
        source: The Python code.
        filename: The file name to give it.

    Returns:
        The exit code, the merged output, and the real folder the script ran in.
    """
    environment = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHON_COLORS": "0",
        "NO_COLOR": "1",
    }
    with tempfile.TemporaryDirectory() as folder:
        real_dir = str(Path(folder).resolve())
        (Path(folder) / filename).write_text(source, encoding="utf-8", newline="\n")
        done = subprocess.run(  # noqa: S603 - runs our own bug zoo scripts
            [sys.executable, filename],
            cwd=folder,
            env=environment,
            capture_output=True,
            timeout=SCRIPT_TIMEOUT_SECONDS,
            check=False,
        )
    output = (done.stdout + done.stderr).decode("utf-8", errors="replace")
    return done.returncode, output, real_dir


def make_query(case: BugCase, variant: Variant) -> str:
    """Run a bug in a variant and return the error text a developer would paste.

    Args:
        case: The bug.
        variant: The circumstances.

    Returns:
        The error text, extracted the same way ``steb run`` extracts it.

    Raises:
        RuntimeError: If the script unexpectedly succeeded.
    """
    exit_code, output, real_dir = run_script(render_source(case, variant), variant.filename)
    if exit_code == 0:
        message = f"bug {case.id} did not fail in variant {variant.name}"
        raise RuntimeError(message)
    return relocate_paths(extract_error_text(output), real_dir, variant)
