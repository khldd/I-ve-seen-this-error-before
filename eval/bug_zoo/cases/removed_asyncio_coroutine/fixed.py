"""Using the asyncio.coroutine decorator, removed in Python 3.11."""
import asyncio


async def fetch_value():
    await asyncio.sleep(0)
    return 42


def main():
    print(asyncio.run(fetch_value()))


main()
