"""Using a regex match without checking that it matched."""
import re


def extract_version(text):
    match = re.search(r"v(\d+\.\d+)", text)
    return match.group(1) if match else None


def main():
    print(extract_version("release candidate"))


main()
