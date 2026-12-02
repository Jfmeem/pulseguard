import asyncio
import re
from datetime import UTC, datetime, timedelta
from math import ceil
from os import getenv
from secrets import token_urlsafe
from time import monotonic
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
LOGIN_ATTEMPTS = 10
LOGIN_WINDOW_SECONDS = 60
LOGIN_MAX_CLIENTS = 4096

passwords = PasswordHash.recommended()
dummy_password_hash = passwords.hash(token_urlsafe(32))
bearer_token = OAuth2PasswordBearer(tokenUrl="auth/token")
router = APIRouter(prefix="/auth", tags=["Authentication"])


class LoginRateLimiter:
    def __init__(self) -> None:
        self.clients: dict[str, tuple[float, int]] = {}

    def record_attempt(self, client: str) -> None:
        now = monotonic()
        # Windows start in insertion order, so only the oldest entries can have expired.
        while self.clients:
            oldest = next(iter(self.clients))
            expires_at, _ = self.clients[oldest]
            if expires_at > now:
                break
            del self.clients[oldest]

        if client in self.clients:
            expires_at, count = self.clients[client]
        elif len(self.clients) >= LOGIN_MAX_CLIENTS:
            expires_at, _ = next(iter(self.clients.values()))
            count = LOGIN_ATTEMPTS
        else:
            expires_at, count = now + LOGIN_WINDOW_SECONDS, 0
        if count >= LOGIN_ATTEMPTS:
            raise HTTPException(
                status_code=429, detail="Too many sign-in attempts. Try again in a minute.",
                headers={"Retry-After": str(ceil(expires_at - now)), "Cache-Control": "no-store"},
            )
        self.clients[client] = (expires_at, count + 1)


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


def issue_token(user: User, secret: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user.id),
            "ver": user.token_version,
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
            options={"require": ["sub", "ver", "iat", "exp", "iss", "aud"]},
        )
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise unauthorized from None
    if not 1 <= user_id <= 2_147_483_647:
        raise unauthorized

    user = await session.get(User, user_id)
    if user is None or user.token_version != claims["ver"]:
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
    request.app.state.login_rate_limiter.record_attempt(request.client.host if request.client else "unknown")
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
    return AccessToken(access_token=issue_token(user, request.app.state.jwt_secret))


@router.get("/me", response_model=UserRead)
async def who_am_i(user: CurrentUser) -> User:
    return user
