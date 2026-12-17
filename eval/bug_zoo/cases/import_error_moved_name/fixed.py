"""Importing a name that moved to another module in Python 3."""
from urllib.parse import urlencode


def build_query(params):
    return urlencode(params)


def main():
    print(build_query({"q": "steb"}))


main()
