"""Reading a UTF-16 file as UTF-8."""
from pathlib import Path


def write_sample(path):
    path.write_text("naïve café", encoding="utf-16")


def read_sample(path):
    return path.read_text(encoding="utf-16")


def main():
    path = Path("sample.txt")
    write_sample(path)
    print(read_sample(path))


main()
