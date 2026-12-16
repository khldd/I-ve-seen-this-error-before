"""Parse external knowledge documents from JSON and JSON Lines files."""

import json
from pathlib import Path
from typing import Any

SUPPORTED_SOURCES = ("stackoverflow", "github")


def load_external_documents(path: str | Path) -> list[dict[str, str | None]]:
    """Load a JSON array, JSON object, or JSON Lines file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"knowledge file not found: {file_path}")

    text = file_path.read_text(encoding="utf-8")
    stripped = text.strip()
    if not stripped:
        raise ValueError("knowledge file must not be empty")

    try:
        if file_path.suffix.lower() == ".jsonl":
            values = [json.loads(line) for line in stripped.splitlines() if line.strip()]
        else:
            parsed = json.loads(stripped)
            values = parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {file_path}: {exc.msg}") from exc

    documents: list[dict[str, str | None]] = []
    for index, value in enumerate(values, start=1):
        if not isinstance(value, dict):
            raise ValueError(f"document {index} must be a JSON object")
        source_id = value.get("id", value.get("source_id"))
        if not isinstance(source_id, (str, int)) or not str(source_id).strip():
            raise ValueError(f"document {index} has no source id")
        documents.append(
            {
                "source_id": str(source_id).strip(),
                "source_url": _optional_string(value, "source_url", "url"),
                "title": _optional_string(value, "title"),
                "body": _optional_string(value, "body", "text", "answer"),
                "author": _optional_string(value, "author"),
                "license": _optional_string(value, "license"),
                "updated_at": _optional_string(value, "updated_at", "updated"),
            }
        )
    return documents


def _optional_string(value: dict[str, Any], *keys: str) -> str | None:
    """Read the first string among several accepted keys."""
    for key in keys:
        item = value.get(key)
        if isinstance(item, str):
            return item
    return None
