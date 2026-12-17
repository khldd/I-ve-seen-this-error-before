import pytest

from steb.ingest.pipeline import process
from steb.retrieval.bm25 import bm25_search, query_terms
from steb.retrieval.dense import DenseIndex, HashingEmbedder
from steb.retrieval.fusion import reciprocal_rank_fusion
from steb.retrieval.hybrid import Retriever, SearchFilters
from steb.retrieval.metrics import recall_at_k, reciprocal_rank, summarize
from steb.retrieval.rerank import OverlapReranker
from steb.retrieval.versions import compare_versions, release_key
from steb.store.models import CaptureContext, Source
from steb.store.sqlite import Store


def tb(exc: str, path: str = "/home/a/p/app.py", line: int = 3, lib: str | None = None) -> str:
    frames = f'  File "{path}", line {line}, in main\n    run()\n'
    if lib:
        frames += f'  File "/v/lib/python3.12/site-packages/{lib}", line 10, in inner\n    x()\n'
    return f"Traceback (most recent call last):\n{frames}{exc}\n"


CORPUS = {
    "keyerror": tb("KeyError: 'database_url'"),
    "pandas_append": tb(
        "AttributeError: 'DataFrame' object has no attribute 'append'",
        lib="pandas/core/generic.py",
    ),
    "no_module": tb("ModuleNotFoundError: No module named 'yaml'"),
    "zero_div": tb("ZeroDivisionError: division by zero"),
    "json": tb("json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)"),
    "index": tb("IndexError: list index out of range"),
    "type_concat": tb('TypeError: can only concatenate str (not "int") to str'),
    "conn": tb("ConnectionRefusedError: [Errno 111] Connection refused"),
}


@pytest.fixture
def store() -> Store:
    s = Store(":memory:")
    for name, text in CORPUS.items():
        project = "web" if name in ("conn", "json") else "data"
        ctx = CaptureContext(
            command=f"python {name}.py",
            project=project,
            exit_code=1,
            packages={"pandas": "1.5.3"} if name == "pandas_append" else {},
        )
        s.upsert_error(process(text, ctx)[0])
    return s


@pytest.fixture
def retriever(store: Store) -> Retriever:
    return Retriever(store, HashingEmbedder(), OverlapReranker())


def name_of(store: Store, rid: int) -> str:
    rec = store.get(rid, details=False)
    assert rec is not None
    cmd = store.occurrences_for(rid)[0].command or ""
    return cmd.removeprefix("python ").removesuffix(".py") if rec else ""


# ---------------------------------------------------------------- fusion


def test_rrf_basic_and_ties() -> None:
    fused = reciprocal_rank_fusion({"a": [1, 2, 3], "b": [3, 1]}, k=60)
    assert [d for d, _ in fused] == [1, 3, 2]
    assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62)


def test_rrf_weights_and_duplicates() -> None:
    fused = reciprocal_rank_fusion({"exact": [9], "bm25": [1, 1, 9]}, weights={"exact": 3.0})
    assert fused[0][0] == 9
    # duplicate id counted once at its best rank
    assert dict(fused)[1] == pytest.approx(1 / 61)


def test_rrf_empty_and_invalid() -> None:
    assert reciprocal_rank_fusion({}) == []
    assert reciprocal_rank_fusion({"a": []}) == []
    with pytest.raises(ValueError):
        reciprocal_rank_fusion({"a": [1]}, k=-1)


# ---------------------------------------------------------------- metrics


def test_metrics() -> None:
    assert recall_at_k(["a", "b", "c"], ["c"], 1) == 0.0
    assert recall_at_k(["a", "b", "c"], ["c"], 3) == 1.0
    assert recall_at_k(["a"], [], 3) == 0.0
    assert reciprocal_rank(["a", "b", "c"], ["b", "c"]) == 0.5
    assert reciprocal_rank(["a"], ["z"]) == 0.0
    s = summarize(
        [
            {"retrieved": ["x", "y"], "relevant": ["y"]},
            {"retrieved": ["y"], "relevant": ["y"]},
            {"retrieved": ["q"], "relevant": []},  # unanswerable: skipped
        ],
        ks=(1, 2),
    )
    assert s == {"n": 2, "recall@1": 0.5, "recall@2": 1.0, "mrr": 0.75}


# ---------------------------------------------------------------- versions


def test_versions() -> None:
    assert release_key("2.2.3") == (2,)
    assert release_key("0.13.1") == (0, 13)
    assert release_key("dev") == ()
    assert compare_versions({"pandas": "2.1.0"}, {"pandas": "2.2.3"}).status == "match"
    mis = compare_versions({"pandas": "2.1.0"}, {"Pandas": "1.5.3"})
    assert mis.status == "mismatch" and "1.5.3" in mis.details[0]
    assert compare_versions({"numpy": "1"}, {"pandas": "1"}).status == "unknown"


# ---------------------------------------------------------------- bm25


def test_query_terms() -> None:
    terms = query_terms("Traceback (most recent call last): KeyError: <STR> line <N> json.decoder")
    assert terms == ["keyerror", "json", "decoder"]


def test_bm25_finds_and_tracks_updates(store: Store) -> None:
    res = bm25_search(store, "ModuleNotFoundError No module named yaml")
    assert res and name_of(store, res[0][0]) == "no_module"
    rid = res[0][0]
    # update path: FTS triggers keep the index in sync
    store.conn.execute(
        "UPDATE records SET normalized_text = 'something else' , exception_type = 'X' WHERE id = ?",
        (rid,),
    )
    assert rid not in [i for i, _ in bm25_search(store, "ModuleNotFoundError yaml")]
    store.delete(rid)
    assert bm25_search(store, "something else") == []


def test_bm25_filters(store: Store) -> None:
    allowed = set(store.ids(project="web"))
    res = bm25_search(store, "KeyError database_url", allowed_ids=allowed)
    assert all(i in allowed for i, _ in res)
    assert bm25_search(store, "KeyError", allowed_ids=set()) == []
    assert bm25_search(store, "the of <N>") == []


# ---------------------------------------------------------------- dense


def test_dense_sync_is_incremental(store: Store) -> None:
    idx = DenseIndex(store, HashingEmbedder())
    assert idx.sync() == len(CORPUS)
    assert idx.sync() == 0
    rid = store.ids()[0]
    store.link_fix(rid, note="fixed")  # bumps updated_at -> re-embed
    assert idx.stale_ids() == [rid]
    assert idx.sync() == 1
    store.delete(rid)
    assert (
        store.conn.execute(
            "SELECT COUNT(*) FROM embeddings WHERE record_id = ?", (rid,)
        ).fetchone()[0]
        == 0
    )


def test_dense_search_and_filter(store: Store) -> None:
    idx = DenseIndex(store, HashingEmbedder())
    idx.sync()
    res = idx.search("ZeroDivisionError: division by zero", limit=3)
    assert name_of(store, res[0][0]) == "zero_div"
    web = set(store.ids(project="web"))
    assert {i for i, _ in idx.search("division", allowed_ids=web)} <= web


# ---------------------------------------------------------------- hybrid


@pytest.mark.parametrize("mode", ["bm25", "dense", "hybrid", "hybrid_rerank"])
def test_variant_retrieves_original(retriever: Retriever, store: Store, mode: str) -> None:
    variant = tb(
        "AttributeError: 'DataFrame' object has no attribute 'append'",
        path="C:\\Users\\zoe\\other\\job.py",
        line=812,
        lib="pandas/core/generic.py",
    )
    hits = retriever.search(variant, k=3, mode=mode)  # type: ignore[arg-type]
    assert name_of(store, hits[0].record.id) == "pandas_append"


def test_exact_match_pinned_first(retriever: Retriever) -> None:
    hits = retriever.search(tb("ZeroDivisionError: division by zero", path="/x/y.py"), k=3)
    assert hits[0].exact and hits[0].confidence == 1.0
    assert all(not h.exact for h in hits[1:])
    assert hits[0].ranks["exact"] == 1


def test_mode_exact_only(retriever: Retriever) -> None:
    assert retriever.search("SomethingNew: never seen", mode="exact") == []
    with pytest.raises(ValueError):
        retriever.search("x", mode="nope")  # type: ignore[arg-type]


def test_filters_and_versions(retriever: Retriever, store: Store) -> None:
    hits = retriever.search("KeyError: 'database_url'", k=5, filters=SearchFilters(project="web"))
    assert hits and all(h.record.project == "web" for h in hits)
    hits = retriever.search(
        CORPUS["pandas_append"], k=1, packages={"pandas": "2.2.0"}, mode="hybrid"
    )
    assert hits[0].version.status == "mismatch"


def test_external_source_filter(store: Store) -> None:
    draft, _ = process(
        "ModuleNotFoundError: No module named 'yaml'",
        source=Source.STACKOVERFLOW,
        project="",
        title="Install yaml",
        url="https://so/q/1",
        solution="pip install pyyaml",
        external_id="so:1",
    )
    store.upsert_error(draft)
    r = Retriever(store, HashingEmbedder())
    hits = r.search("No module named 'yaml'", filters=SearchFilters(source="stackoverflow"))
    assert len(hits) == 1 and hits[0].record.url == "https://so/q/1"
