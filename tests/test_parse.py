from conftest import load_fixture
from steb.ingest.parse import parse_error


def test_simple_python() -> None:
    text = (
        "Traceback (most recent call last):\n"
        '  File "/srv/app/main.py", line 3, in <module>\n'
        "    int('x')\n"
        "ValueError: invalid literal for int() with base 10: 'x'\n"
    )
    p = parse_error(text)
    assert p.language == "python"
    assert p.exception_type == "ValueError"
    assert p.message == "invalid literal for int() with base 10: 'x'"
    assert len(p.frames) == 1
    f = p.frames[0]
    assert (f.file, f.line, f.function, f.code) == ("/srv/app/main.py", 3, "<module>", "int('x')")
    assert not f.is_library


def test_chained_python_keeps_final_exception() -> None:
    p = parse_error(load_fixture("py_chained.txt"))
    assert p.exception_type == "RuntimeError"
    assert p.message == "missing setting database_url"
    assert p.chain == ["KeyError"]
    assert [f.function for f in p.frames] == ["<module>", "load"]


def test_library_frames_windows_site_packages() -> None:
    p = parse_error(load_fixture("py_pandas_win.txt"))
    assert p.exception_type == "AttributeError"
    assert [f.is_library for f in p.frames] == [False, True]
    assert p.frames[1].package == "pandas"
    assert p.libraries == ["pandas"]
    assert p.frames[0].code == "df = df.append(row, ignore_index=True)"


def test_stdlib_frames_are_library() -> None:
    text = (
        "Traceback (most recent call last):\n"
        '  File "/home/u/x.py", line 1, in <module>\n'
        "    json.loads('{')\n"
        '  File "/usr/lib/python3.12/json/__init__.py", line 346, in loads\n'
        "    return _default_decoder.decode(s)\n"
        '  File "C:\\Python312\\Lib\\json\\decoder.py", line 337, in decode\n'
        "    obj, end = self.raw_decode(s, idx=_w(s, 0).end())\n"
        '  File "<frozen importlib._bootstrap>", line 1, in _find\n'
        "json.decoder.JSONDecodeError: Expecting property name: line 1 column 2 (char 1)\n"
    )
    p = parse_error(text)
    assert [f.package for f in p.frames] == [
        None,
        "stdlib:json",
        "stdlib:json",
        "stdlib:importlib",
    ]
    assert p.exception_type == "json.decoder.JSONDecodeError"
    assert p.libraries == []  # stdlib is not a third-party library


def test_user_lib_folder_is_not_library() -> None:
    text = 'Traceback (most recent call last):\n  File "/proj/lib/util.py", line 1, in f\nE: x\n'
    assert not parse_error(text).frames[0].is_library


def test_syntax_error_without_traceback_header() -> None:
    text = '  File "/srv/x.py", line 1\n    def f(:\n          ^\nSyntaxError: invalid syntax\n'
    p = parse_error(text)
    assert p.exception_type == "SyntaxError"
    assert p.message == "invalid syntax"
    assert p.frames[0].code == "def f(:"


def test_multiline_message_and_trailing_output() -> None:
    text = (
        "Traceback (most recent call last):\n"
        '  File "a.py", line 1, in <module>\n'
        "    f()\n"
        "ValueError: line one\n"
        "line two\n"
        "\n"
        "some unrelated log line\n"
    )
    assert parse_error(text).message == "line one\nline two"


def test_pytest_short_traceback() -> None:
    p = parse_error(load_fixture("pytest_short.txt"))
    assert p.language == "python"
    assert p.exception_type == "ZeroDivisionError"
    assert p.message == "division by zero"
    assert p.frames[0].file == "calc.py"


def test_node_stack() -> None:
    p = parse_error(load_fixture("node_type_error.txt"))
    assert p.language == "javascript"
    assert p.exception_type == "TypeError"
    assert p.message == "Cannot read properties of undefined (reading 'name')"
    # outermost first; node prints innermost first
    assert p.frames[-1].function == "render"
    assert {f.package for f in p.library_frames} == {"node:internal", "@acme/runner"}
    assert p.libraries == ["@acme/runner"]


def test_node_error_code() -> None:
    text = (
        "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'express' imported from /app/x.mjs\n"
        "    at packageResolve (node:internal/modules/esm/resolve:854:9)\n"
    )
    assert parse_error(text).exception_type == "Error [ERR_MODULE_NOT_FOUND]"


def test_generic_fallbacks() -> None:
    assert parse_error("boom\nFooError: it broke\n").exception_type == "FooError"
    rust = parse_error("error[E0425]: cannot find value `x` in this scope")
    assert rust.exception_type == "error[E0425]"
    assert rust.language == "unknown"
    p = parse_error("something odd happened\n\n")
    assert p.exception_type == ""
    assert p.message == "something odd happened"
    assert parse_error("").message == ""


def test_crlf_input() -> None:
    text = (
        "Traceback (most recent call last):\r\n"
        '  File "a.py", line 1, in <module>\r\n'
        "KeyError: 1\r\n"
    )
    assert parse_error(text).exception_type == "KeyError"
