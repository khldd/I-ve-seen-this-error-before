"""Opening a relative path that depends on the working directory."""


def read_settings(path):
    with open(path) as handle:
        return handle.read()


def main():
    print(read_settings("config/settings.ini"))


main()
