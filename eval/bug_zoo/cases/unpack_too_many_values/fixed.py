"""Unpacking a row with more columns than expected."""


def split_row(row):
    name, age, *_ = row
    return name, age


def main():
    print(split_row(["ana", 31, "ottawa"]))


main()
