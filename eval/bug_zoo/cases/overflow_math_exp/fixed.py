"""Exponentiating a value that is too large for a float."""
import math


def growth(rate):
    return math.exp(min(rate, 700))


def main():
    print(growth(1000))


main()
