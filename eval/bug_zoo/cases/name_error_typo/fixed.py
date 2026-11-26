"""A typo in a variable name."""


def total_price(prices):
    total = 0
    for price in prices:
        total += price
    return total


def main():
    print(total_price([3, 4, 5]))


main()
