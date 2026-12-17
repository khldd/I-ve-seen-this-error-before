"""Pairing two lists of different lengths with zip(strict=True)."""


def pair_up(names, scores):
    return list(zip(names, scores, strict=True))


def main():
    print(pair_up(["ana", "ben", "caro"], [90, 85]))


main()
