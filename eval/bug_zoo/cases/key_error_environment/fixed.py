"""Reading a required environment variable that is not set."""
import os


def database_url():
    return os.environ.get("STEB_ZOO_DATABASE_URL", "sqlite:///local.db")


def main():
    print(database_url())


main()
