"""Deleting from a dict while looping over it."""


def prune(cache):
    for key, value in list(cache.items()):
        if value is None:
            del cache[key]
    return cache


def main():
    print(prune({"a": 1, "b": None, "c": 3}))


main()
