"""A config lookup for a key that was never set."""


def load_config():
    return {"host": "localhost", "port": 8080}


def get_timeout(config):
    return config["timeout"]


def main():
    config = load_config()
    print("timeout:", get_timeout(config))


main()
