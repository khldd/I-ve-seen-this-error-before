"""Taking the first result of a search that found nothing."""


def search(query, documents):
    return [doc for doc in documents if query in doc]


def best_match(query, documents):
    results = search(query, documents)
    return results[0] if results else None


def main():
    docs = ["alpha release notes", "beta release notes"]
    print(best_match("gamma", docs))


main()
