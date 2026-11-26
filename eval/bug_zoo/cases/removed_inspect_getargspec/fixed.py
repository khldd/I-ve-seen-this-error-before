"""Calling inspect.getfullargspec, removed in Python 3.11."""
import inspect


def handler(request, timeout=5):
    return request


def argument_names(func):
    return inspect.getfullargspec(func).args


def main():
    print(argument_names(handler))


main()
