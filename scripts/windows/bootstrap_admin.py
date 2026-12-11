"""One-time admin API key creation inside Gateway container, read via stdin.

This never prints the database path and only emits the newly generated key.
The PowerShell launcher captures it and stores it using Windows DPAPI.
"""

import asyncio

from gateway.main import DB_PATH
from gateway.storage.api_keys import SQLiteAPIKeyStore


async def main():
    store = SQLiteAPIKeyStore(DB_PATH)
    await store.initialize()
    print(await store.create_key("windows-demo-admin", is_admin=True))


if __name__ == "__main__":
    asyncio.run(main())
