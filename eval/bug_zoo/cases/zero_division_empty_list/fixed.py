"""Averaging an empty list."""


def average(values):
    return sum(values) / len(values) if values else 0.0


def report(values):
    return f"average = {average(values):.2f}"


def main():
    print(report([]))


main()
