"""Parsing a user-supplied port number."""


def parse_port(text):
    return int(text)


def main():
    port = parse_port("80a")
    print("port", port)


main()
