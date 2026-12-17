"""Parsing JSON that uses single quotes."""
import json


def parse_payload(text):
    return json.loads(text)


def main():
    payload = parse_payload("{'name': 'steb', 'version': 1}")
    print(payload["name"])


main()
