"""Signs in to Telegram once on your own computer and prints a session string for the TELEGRAM_SESSION secret."""
import asyncio
import getpass

from telethon import TelegramClient
from telethon.sessions import StringSession


async def main() -> None:
    api_id = int(input("Telegram API ID: ").strip())
    api_hash = input("Telegram API hash: ").strip()
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.start(phone=lambda: input("Phone number (with country code): ").strip(),
                       code_callback=lambda: input("Login code from Telegram: ").strip(),
                       password=lambda: getpass.getpass("Two-step verification password: "))
    me = await client.get_me()
    print()
    print(f"Signed in as {me.first_name}. Paste this whole line into the TELEGRAM_SESSION secret.")
    print("It gives full access to your Telegram account: never share it or commit it.")
    print()
    print(client.session.save())
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
