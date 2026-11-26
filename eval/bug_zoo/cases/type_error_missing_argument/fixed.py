"""Calling a function without a required argument."""


def greet(name, greeting):
    return f"{greeting}, {name}!"


def main():
    print(greet("ana", "hello"))


main()
