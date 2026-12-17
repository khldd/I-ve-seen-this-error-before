import pytest

from steb.ingest.normalize import message_template, normalize_text, shorten_path


@pytest.mark.parametrize(
    ("path", "short"),
    [
        (
            "C:\\Users\\<USER>\\proj\\.venv\\Lib\\site-packages\\pandas\\core\\frame.py",
            "pandas/core/frame.py",
        ),
        ("/usr/lib/python3/dist-packages/requests/api.py", "requests/api.py"),
        ("/home/u/web/node_modules/express/lib/router.js", "express/lib/router.js"),
        ("/home/u/proj/app/main.py", "main.py"),
        ("D:\\work\\x.py", "x.py"),
    ],
)
def test_shorten_path(path: str, short: str) -> None:
    assert shorten_path(path) == short


def test_normalize_traceback() -> None:
    text = (
        'File "/home/<USER>/proj/app.py", line 42, in main\n'
        "    ^^^^^^\n"
        "obj at 0x7f3a2b1c4d90 id 123e4567-e89b-12d3-a456-426614174000 "
        "at 2024-03-12T10:22:01Z took 1234567 ms in /tmp/tmpab12cd34/out.txt"
    )
    out = normalize_text(text)
    assert 'File "app.py", line <N>, in main' in out
    assert "^^^" not in out
    for token in ("<ADDR>", "<UUID>", "<TIME>", "<NUM>"):
        assert token in out
    assert "out.txt" in out
    assert "tmpab12cd34" not in out


def test_normalize_node_positions() -> None:
    out = normalize_text("    at render (/Users/<USER>/web/src/index.js:12:28)")
    assert out == "at render (index.js:<N>)"


def test_normalize_is_stable_across_machines() -> None:
    a = 'File "/home/a/x/app.py", line 3\nKeyError: 1'
    b = 'File "C:\\Users\\b\\y\\app.py", line 99\nKeyError: 1'
    assert normalize_text(a) == normalize_text(b)


@pytest.mark.parametrize(
    ("message", "template"),
    [
        (
            "'DataFrame' object has no attribute 'append'",
            "'DataFrame' object has no attribute 'append'",
        ),
        (
            "invalid literal for int() with base 10: 'abc def'",
            "invalid literal for int() with base <NUM>: <STR>",
        ),
        (
            "index 5 is out of bounds for axis 0 with size 3",
            "index <NUM> is out of bounds for axis <NUM> with size <NUM>",
        ),
        ("No module named 'pandas'", "No module named 'pandas'"),
        (
            "[Errno 2] No such file or directory: '/data/x 1.csv'",
            "[Errno <NUM>] No such file or directory: <STR>",
        ),
        ("could not convert string to float: '3,5'", "could not convert string to float: <STR>"),
    ],
)
def test_message_template(message: str, template: str) -> None:
    assert message_template(message) == template


def test_template_first_line_only() -> None:
    assert message_template("first\nsecond") == "first"
