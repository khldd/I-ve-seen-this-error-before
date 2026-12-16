# Bug zoo

The scripts in this directory are reproducible `KeyError`, `IndexError`, `TypeError`,
`ValueError`, `FileNotFoundError`, and `ModuleNotFoundError` examples. They use only the Python
standard library and require Python 3.11 or newer.

Run one while developing:

```powershell
uv run steb run -- python eval/bug_zoo/key_error.py
```

For each case:

- `*.py` triggers the original error.
- `*_fixed.py` demonstrates the reference fix.
- `manifest.json` records the scenario id, exception type, failure command, reference fix, and
  exact error text.

The fixed variants must exit successfully. The bug scripts are expected to fail and are therefore
not suitable as normal test-suite fixtures.
