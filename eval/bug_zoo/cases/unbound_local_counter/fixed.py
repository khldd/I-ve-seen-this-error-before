"""Updating a module-level counter inside a function."""

count = 0


def increment():
    global count
    count += 1
    return count


def main():
    print(increment())


main()
