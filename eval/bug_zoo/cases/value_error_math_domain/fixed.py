"""Square root of a negative number."""
import math


def side_length(area):
    return math.sqrt(abs(area))


def main():
    print(side_length(-4))


main()
