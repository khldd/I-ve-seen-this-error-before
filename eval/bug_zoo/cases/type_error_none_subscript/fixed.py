"""Indexing the result of a function that returned None."""


def find_user(users, name):
    for user in users:
        if user["name"] == name:
            return user


def first_letter(users, name):
    user = find_user(users, name)
    return user["name"][0] if user else None


def main():
    print(first_letter([{"name": "ana"}], "ben"))


main()
