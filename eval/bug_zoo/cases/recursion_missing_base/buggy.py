"""A recursive function without a base case."""


def factorial(n):
    return n * factorial(n - 1)


def main():
    print(factorial(5))


main()
