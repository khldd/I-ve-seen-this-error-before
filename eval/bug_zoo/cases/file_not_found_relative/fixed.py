"""Opening a relative path that depends on the working directory."""


def read_settings(path):
    try:
        with open(path) as handle:
            return handle.read()
    except FileNotFoundError:
        return ""


def main():
    print(read_settings("config/settings.ini"))


main()
