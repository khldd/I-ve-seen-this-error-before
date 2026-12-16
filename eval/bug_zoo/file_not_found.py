"""Trigger a missing file."""

from pathlib import Path

path = Path("eval/bug_zoo/missing.txt")
print(path.read_text(encoding="utf-8"))
