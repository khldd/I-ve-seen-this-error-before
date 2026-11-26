"""Using an abstract base class from its pre-3.10 location."""
import collections.abc


def is_mapping(value):
    return isinstance(value, collections.abc.Mapping)


def main():
    print(is_mapping({"a": 1}))


main()
