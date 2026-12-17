"""Building a message by adding an int to a string."""


def describe(name, count):
    return "User " + name + " has " + str(count) + " items"


def main():
    print(describe("ana", 3))


main()
