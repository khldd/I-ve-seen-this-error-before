"""Reading a required environment variable that is not set."""
import os


def database_url():
    return os.environ["STEB_ZOO_DATABASE_URL"]


def main():
    print(database_url())


main()
