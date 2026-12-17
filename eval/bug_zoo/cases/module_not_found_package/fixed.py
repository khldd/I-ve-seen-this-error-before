"""Importing a third-party package that is not installed."""
import csv


def read_rows(text):
    return list(csv.reader(text.splitlines()))


def main():
    print(read_rows("a,b\n1,2"))


main()
