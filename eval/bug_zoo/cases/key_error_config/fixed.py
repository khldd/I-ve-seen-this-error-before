"""A config lookup for a key that was never set."""


def load_config():
    return {"host": "localhost", "port": 8080}


def get_timeout(config):
    return config.get("timeout", 30)


def main():
    config = load_config()
    print("timeout:", get_timeout(config))


main()
