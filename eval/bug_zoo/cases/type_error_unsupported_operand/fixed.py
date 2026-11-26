"""Adding an integer and a string read from user input."""


def add_offset(base, offset):
    return base + int(offset)


def main():
    print(add_offset(10, "5"))


main()
