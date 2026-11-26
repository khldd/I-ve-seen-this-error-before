"""Averaging an empty list."""


def average(values):
    return sum(values) / len(values)


def report(values):
    return f"average = {average(values):.2f}"


def main():
    print(report([]))


main()
