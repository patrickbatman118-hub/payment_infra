import asyncio
from getpass import getpass

from app.auth.repository import create_user, get_user_by_email
from app.auth.utils import hash_password
from app.core.database import AsyncSessionFactory, engine
from app.core.logging import logger
from app.models.auth import User


async def main():
    email = input("Email: ").strip()
    name = input("Name: ").strip() or None
    password = getpass("Password: ")

    try:
        async with AsyncSessionFactory() as db:
            existing = await get_user_by_email(email, db)
            if existing:
                logger.info(f"User already exists with id {existing.id}")
                return

            user = User(
                email=email,
                password_hash=hash_password(password),
                name=name,
                platform_role="platform_admin",
            )
            user = await create_user(user, db)
            print(user.id)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
