"""Raising StopIteration inside a generator."""


def numbers():
    yield 1
    raise StopIteration


def main():
    print(list(numbers()))


main()
