"""Importing a third-party package that is not installed."""
import fastcsvparser


def read_rows(text):
    return fastcsvparser.parse(text)


def main():
    print(read_rows("a,b\n1,2"))


main()
