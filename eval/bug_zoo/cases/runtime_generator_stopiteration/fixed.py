"""Raising StopIteration inside a generator."""


def numbers():
    yield 1
    return


def main():
    print(list(numbers()))


main()
