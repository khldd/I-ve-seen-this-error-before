import pytest

from steb.ingest.redact import redact

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"

SECRETS = [
    ("aws_access_key", "key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE"),
    ("github_token", "token ghp_" + "A1b2" * 9 + " here", "ghp_" + "A1b2" * 9),
    ("github_token", "github_pat_" + "x" * 30, "github_pat_" + "x" * 30),
    ("openai_key", "OPENAI sk-proj-" + "a" * 40, "sk-proj-" + "a" * 40),
    ("anthropic_key", "sk-ant-api03-" + "b" * 40, "sk-ant-api03-" + "b" * 40),
    ("slack_token", "xoxb-1234567890-abcdefghij", "xoxb-1234567890-abcdefghij"),
    ("google_api_key", "AIza" + "c" * 35, "AIza" + "c" * 35),
    ("jwt", f"auth {JWT}", "eyJhbGciOiJIUzI1NiJ9"),
    ("bearer_token", "Authorization: Bearer abcdef1234567890xyz", "abcdef1234567890xyz"),
    ("url_credentials", "postgres://admin:s3cr3t@db.local:5432/app", "s3cr3t"),
    ("secret_assignment", "password=hunter22 next", "hunter22"),
    ("secret_assignment", '{"api_key": "zzzz-1234"}', "zzzz-1234"),
    ("secret_assignment", "DB_PASSWORD = 'pa55word'", "pa55word"),
    ("email", "contact jane.doe@example.org now", "jane.doe@example.org"),
    ("home_user", 'File "C:\\Users\\jane\\proj\\a.py"', "jane"),
    ("home_user", 'File "/home/jane/proj/a.py"', "jane"),
    ("home_user", 'File "/Users/jane/proj/a.py"', "jane"),
    (
        "private_key",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
        "MIIEow",
    ),
]


@pytest.mark.parametrize(("rule", "text", "secret"), SECRETS)
def test_rule_redacts(rule: str, text: str, secret: str) -> None:
    result = redact(text)
    assert secret not in result.text
    assert result.counts.get(rule, 0) >= 1


@pytest.mark.parametrize(
    "text",
    [
        "KeyError: 'token'",
        "ValueError: invalid literal for int() with base 10: 'abc'",
        "ModuleNotFoundError: No module named 'pandas'",
        'File "/opt/app/main.py", line 3, in <module>',
        "TypeError: unsupported operand type(s) for +: 'int' and 'str'",
    ],
)
def test_ordinary_error_text_untouched(text: str) -> None:
    assert redact(text).text == text


@pytest.mark.parametrize(("rule", "text", "secret"), SECRETS)
def test_idempotent(rule: str, text: str, secret: str) -> None:
    once = redact(text).text
    twice = redact(once)
    assert twice.text == once
    assert twice.total == 0


def test_placeholders_keep_context() -> None:
    out = redact("postgres://admin:s3cr3t@db.local/app").text
    assert out == "postgres://<REDACTED:url_credentials>@db.local/app"
    assert redact("Bearer abcdefghijkl").text == "Bearer <REDACTED:bearer_token>"
    assert redact("C:\\Users\\jane\\x.py").text == "C:\\Users\\<USER>\\x.py"
    assert redact("C:\\\\Users\\\\jane\\\\x.py").text == "C:\\\\Users\\\\<USER>\\\\x.py"


def test_extra_literals() -> None:
    out = redact("hello KHLD-WLH, path /srv/KHLD-WLH/x", extra_literals=["KHLD-WLH", "ab"])
    assert "KHLD-WLH" not in out.text
    assert out.counts["literal"] == 2
    # short literals are ignored
    assert redact("ab ab", extra_literals=["ab"]).text == "ab ab"
