from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "src" / "steb" / "web" / "app.py")


def test_every_page_renders_without_error(steb_home: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    for page in ("Memory", "Search", "Benchmarks"):
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, page
        assert at.header[0].value.startswith(page.split()[0])
