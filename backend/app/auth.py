import asyncio
import re
from datetime import UTC, datetime, timedelta
from os import getenv
from secrets import token_urlsafe
from typing import Annotated, Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from .dependencies import Session
from .models import User

TOKEN_LIFETIME = timedelta(minutes=30)
TOKEN_ISSUER = "pulseguard"
TOKEN_AUDIENCE = "pulseguard-api"
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128
USERNAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]{2,31}")

passwords = PasswordHash.recommended()
dummy_password_hash = passwords.hash(token_urlsafe(32))
bearer_token = OAuth2PasswordBearer(tokenUrl="auth/token")
router = APIRouter(prefix="/auth", tags=["Authentication"])


class AccessToken(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str


def normalize_username(username: str) -> str:
    return username.strip().lower()


def signing_key() -> str:
    secret = getenv("PULSEGUARD_JWT_SECRET")
    if secret is None:
        return token_urlsafe(32)
    if len(secret.encode()) < 32:
        raise ValueError("PULSEGUARD_JWT_SECRET must be at least 32 bytes long")
    return secret


def issue_token(user_id: int, secret: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": TOKEN_ISSUER,
            "aud": TOKEN_AUDIENCE,
            "iat": now,
            "exp": now + TOKEN_LIFETIME,
        },
        secret,
        algorithm="HS256",
    )


async def current_user(
    request: Request, token: Annotated[str, Depends(bearer_token)], session: Session
) -> User:
    unauthorized = HTTPException(
        status_code=401,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        claims = jwt.decode(
            token,
            request.app.state.jwt_secret,
            algorithms=["HS256"],
            issuer=TOKEN_ISSUER,
            audience=TOKEN_AUDIENCE,
            options={"require": ["sub", "iat", "exp", "iss", "aud"]},
        )
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise unauthorized from None
    if not 1 <= user_id <= 2_147_483_647:
        raise unauthorized

    user = await session.get(User, user_id)
    if user is None:
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@router.post("/token", response_model=AccessToken)
async def login(
    request: Request,
    response: Response,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: Session,
) -> AccessToken:
    invalid_login = HTTPException(
        status_code=401,
        detail="Invalid username or password",
        headers={"WWW-Authenticate": "Bearer"},
    )
    username = normalize_username(form.username)
    if not USERNAME_PATTERN.fullmatch(username) or len(form.password) > PASSWORD_MAX_LENGTH:
        raise invalid_login

    async with request.app.state.password_checks:
        user = await session.scalar(select(User).where(User.username == username))
        password_hash = user.password_hash if user is not None else dummy_password_hash
        valid = await asyncio.to_thread(passwords.verify, form.password, password_hash)
    if user is None or not valid:
        raise invalid_login

    response.headers["Cache-Control"] = "no-store"
    return AccessToken(access_token=issue_token(user.id, request.app.state.jwt_secret))


@router.get("/me", response_model=UserRead)
async def who_am_i(user: CurrentUser) -> User:
    return user
