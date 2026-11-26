"""The catalog of bugs in ``eval/bug_zoo``.

``catalog.json`` lists every bug with its metadata; each bug has a folder
``cases/<id>/`` holding ``buggy.py`` (crashes) and ``fixed.py`` (works).
"""

import json
from dataclasses import dataclass
from pathlib import Path

CATALOG_FILE = "catalog.json"


class CatalogError(ValueError):
    """Raised when the bug zoo catalog is inconsistent (duplicate id, missing file...)."""


@dataclass(frozen=True, slots=True)
class BugCase:
    """One bug of the zoo.

    Attributes:
        id: Unique identifier, also the folder name.
        category: Kind of error (``key_index``, ``import``, ``removed_api``...), used to report
            results per category.
        exc_type: The exception class the buggy script must raise.
        in_memory: True if the bug goes into the personal memory. Bugs with ``False`` are
            held out: their errors become the *unanswerable* questions.
        fix_note: What the developer would write with ``steb fix``.
        rename: Identifiers to rename in the ``rename`` variant (old name -> new name).
        folder: The folder containing ``buggy.py`` and ``fixed.py``.
    """

    id: str
    category: str
    exc_type: str
    in_memory: bool
    fix_note: str
    rename: dict[str, str]
    folder: Path

    @property
    def buggy_path(self) -> Path:
        """Path of the script that crashes."""
        return self.folder / "buggy.py"

    @property
    def fixed_path(self) -> Path:
        """Path of the script with the fix applied."""
        return self.folder / "fixed.py"


def zoo_root() -> Path:
    """Return the default location of the bug zoo (``eval/bug_zoo`` in the repository)."""
    return Path(__file__).resolve().parents[3] / "eval" / "bug_zoo"


def load_catalog(root: Path | None = None) -> list[BugCase]:
    """Load and validate the catalog.

    Args:
        root: The bug zoo folder (defaults to ``eval/bug_zoo``).

    Returns:
        The bugs, in catalog order (this order fixes the error ids of the memory).

    Raises:
        CatalogError: If an id is duplicated or a script is missing.
    """
    base = root if root is not None else zoo_root()
    entries = json.loads((base / CATALOG_FILE).read_text(encoding="utf-8"))
    cases: list[BugCase] = []
    seen: set[str] = set()
    for entry in entries:
        case = BugCase(
            id=entry["id"],
            category=entry["category"],
            exc_type=entry["exc_type"],
            in_memory=entry["in_memory"],
            fix_note=entry["fix_note"],
            rename=dict(entry["rename"]),
            folder=base / "cases" / entry["id"],
        )
        if case.id in seen:
            message = f"duplicate bug id in catalog: {case.id}"
            raise CatalogError(message)
        seen.add(case.id)
        for path in (case.buggy_path, case.fixed_path):
            if not path.is_file():
                message = f"missing file for bug {case.id}: {path}"
                raise CatalogError(message)
        cases.append(case)
    return cases
