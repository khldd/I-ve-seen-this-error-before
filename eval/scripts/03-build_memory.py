"""Step 3 (demo): fill your real steb memory with the bug zoo, as if you had hit every bug.

Every in-memory bug is run, its error is recorded through the same code as ``steb run`` and its
reference fix is linked as ``steb fix`` would. Afterwards ``steb list`` shows the 24 bugs and
``steb ask`` / the MCP server / the web UI can answer questions about them.

Run from the repository root:   uv run python eval/scripts/03-build_memory.py
The memory lives in ``STEB_HOME`` (see ``.env``); running it twice only adds occurrences.
"""

from steb.capture.service import open_store
from steb.retrieval.hybrid import build_retriever
from steb.zoo.build import build_memory
from steb.zoo.catalog import load_catalog

store = open_store()
record_ids = build_memory(store, load_catalog())
print(f"recorded {len(record_ids)} bugs with their fixes")
indexed = build_retriever(store).sync()
print(f"indexed {indexed} records for search")
