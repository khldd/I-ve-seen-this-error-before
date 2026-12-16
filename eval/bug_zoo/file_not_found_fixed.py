"""Demonstrate a file existence check."""

from pathlib import Path

path = Path("eval/bug_zoo/missing.txt")
if path.exists():
    print(path.read_text(encoding="utf-8"))
else:
    print("File not found")
