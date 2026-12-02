import argparse
import asyncio
from getpass import getpass

from sqlalchemy import insert, literal, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    USERNAME_PATTERN,
    normalize_username,
    passwords,
)
from .database import database_url, make_engine, migrate_database
from .models import Monitor, MonitorOwnership, User


async def hash_password(password: str) -> str:
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise ValueError(
            f"Use a password between {PASSWORD_MIN_LENGTH} and {PASSWORD_MAX_LENGTH} characters"
        )
    return await asyncio.to_thread(passwords.hash, password)


async def create_account(session: AsyncSession, username: str, password: str) -> User:
    username = normalize_username(username)
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError(
            "Use 3 to 32 letters, numbers, periods, hyphens, or underscores, "
            "starting with a letter or number"
        )
    user = User(username=username, password_hash=await hash_password(password))
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise ValueError("That username is already in use") from error
    return user


async def reset_password(session: AsyncSession, username: str, password: str) -> User:
    password_hash = await hash_password(password)
    statement = (
        update(User).where(User.username == normalize_username(username))
        .values(password_hash=password_hash, token_version=User.token_version + 1)
        .returning(User)
    )
    user = await session.scalar(statement)
    if user is None:
        raise ValueError("Account not found")

    await session.commit()
    return user


async def claim_existing(session: AsyncSession, username: str) -> int:
    user_id = await session.scalar(
        select(User.id).where(User.username == normalize_username(username))
    )
    if user_id is None:
        raise ValueError("Account not found. Create it first with the create command")

    assignments = select(Monitor.id, literal(user_id)).where(
        ~select(MonitorOwnership.monitor_id).where(MonitorOwnership.monitor_id == Monitor.id).exists()
    )
    claim = (
        insert(MonitorOwnership)
        .from_select(["monitor_id", "user_id"], assignments)
        .returning(MonitorOwnership.monitor_id)
    )
    monitor_ids = list(await session.scalars(claim))
    await session.commit()
    return len(monitor_ids)


async def run_command(action: str, username: str, password: str = "") -> None:
    engine = make_engine(database_url())
    try:
        await migrate_database(engine)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            if action == "create":
                user = await create_account(session, username, password)
                print(f"Created account {user.username}.")
            elif action == "reset-password":
                user = await reset_password(session, username, password)
                print(f"Reset password for {user.username}.")
            else:
                count = await claim_existing(session, username)
                print(f"Assigned {count} unowned monitor(s) to {normalize_username(username)}.")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage PulseGuard accounts")
    parser.add_argument("action", choices=["create", "reset-password", "claim-existing"])
    parser.add_argument("username")
    args = parser.parse_args()
    password = ""
    if args.action in ("create", "reset-password"):
        password = getpass("New password: " if args.action == "reset-password" else "Password: ")
        if password != getpass("Repeat password: "):
            parser.error("Passwords must match")
    try:
        asyncio.run(run_command(args.action, args.username, password))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
