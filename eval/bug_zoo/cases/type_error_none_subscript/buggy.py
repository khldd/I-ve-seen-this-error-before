"""Indexing the result of a function that returned None."""


def find_user(users, name):
    for user in users:
        if user["name"] == name:
            return user


def first_letter(users, name):
    return find_user(users, name)["name"][0]


def main():
    print(first_letter([{"name": "ana"}], "ben"))


main()
