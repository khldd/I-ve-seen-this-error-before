from conftest import load_fixture
from steb.ingest.fingerprint import content_hash, fingerprint, fingerprint_parts
from steb.ingest.parse import parse_error
from steb.ingest.redact import redact


def fp(text: str) -> str:
    return fingerprint(parse_error(redact(text).text))


def tb(path: str, line: int, func: str, exc: str) -> str:
    return (
        "Traceback (most recent call last):\n"
        f'  File "{path}", line {line}, in {func}\n'
        "    do_something()\n"
        f"{exc}\n"
    )


def test_superficial_variants_share_fingerprint() -> None:
    base = fp(tb("/home/alice/proj/app.py", 10, "main", "ValueError: could not convert: '3,5'"))
    variants = [
        tb("C:\\Users\\bob\\code\\other.py", 99, "run", "ValueError: could not convert: '1,2'"),
        tb("/Users/carol/x/y/app.py", 1, "handler", "ValueError: could not convert: 'a b'"),
        tb("/srv/app.py", 12345, "main", "ValueError: could not convert: '7,7'"),
    ]
    for v in variants:
        assert fp(v) == base


def test_different_errors_differ() -> None:
    a = fp(tb("/p/a.py", 1, "f", "KeyError: 'user_id'"))
    b = fp(tb("/p/a.py", 1, "f", "IndexError: list index out of range"))
    c = fp(tb("/p/a.py", 1, "f", "KeyError: 'email'"))
    d = fp(tb("/p/a.py", 1, "f", "AttributeError: 'list' object has no attribute 'foo'"))
    e = fp(tb("/p/a.py", 1, "f", "AttributeError: 'DataFrame' object has no attribute 'append'"))
    assert len({a, b, c, d, e}) == 5


def test_library_frame_is_part_of_fingerprint() -> None:
    text = load_fixture("py_pandas_win.txt")
    parts = fingerprint_parts(parse_error(redact(text).text))
    assert parts[-1] == "pandas|pandas/core/generic.py|__getattr__"
    # The same error raised from user code only (no library frame) is a different group.
    user_only = tb(
        "/p/a.py", 1, "f", "AttributeError: 'DataFrame' object has no attribute 'append'"
    )
    assert fp(text) != fp(user_only)


def test_library_frame_survives_different_install_locations() -> None:
    win = load_fixture("py_pandas_win.txt")
    posix = win.replace(
        "C:\\Users\\alice\\work\\report\\.venv\\Lib\\site-packages\\pandas\\core\\generic.py",
        "/home/zed/.venv/lib/python3.12/site-packages/pandas/core/generic.py",
    ).replace("C:\\Users\\alice\\work\\report\\build.py", "/home/zed/build.py")
    assert fp(win) == fp(posix)


def test_fingerprint_shape_and_content_hash() -> None:
    f = fp("KeyError: 'x'")
    assert len(f) == 16
    int(f, 16)
    assert content_hash("a") == content_hash("a") != content_hash("b")
