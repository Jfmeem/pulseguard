import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime
from os import getenv
from typing import Any

import httpx
from sqlalchemy import or_, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import SentryEvent
from .schemas import SentrySyncRead

REGIONAL_HOSTS = {"us": "https://us.sentry.io", "de": "https://de.sentry.io"}
MAX_PAGES = 5
PROJECT_SLUG = re.compile(r"[A-Za-z0-9_-]{1,64}")
EVENT_ID = re.compile(r"[0-9a-fA-F]{32}")


@dataclass(frozen=True)
class SentrySettings:
    organization: str
    project: str
    username: str
    monitor_id: int
    host: str
    token: str = field(repr=False)
    service: str
    environment: str

    @classmethod
    def from_environment(cls) -> "SentrySettings":
        organization = getenv("PULSEGUARD_SENTRY_ORG", "").strip()
        project = getenv("PULSEGUARD_SENTRY_PROJECT", "").strip()
        username = getenv("PULSEGUARD_SENTRY_USERNAME", "").strip().lower()
        monitor = getenv("PULSEGUARD_SENTRY_MONITOR_ID", "").strip()
        token = getenv("PULSEGUARD_SENTRY_AUTH_TOKEN", "").strip()
        service = getenv("PULSEGUARD_SENTRY_SERVICE", "pulseguard-demo").strip()
        environment = getenv("PULSEGUARD_SENTRY_ENVIRONMENT", "development").strip()
        host = REGIONAL_HOSTS.get(getenv("PULSEGUARD_SENTRY_REGION", "us").strip().lower())
        if not all((organization, project, username, monitor, token)):
            raise ValueError("Configure the Sentry organization, project, username, monitor ID, and read token")
        if not PROJECT_SLUG.fullmatch(organization) or not PROJECT_SLUG.fullmatch(project):
            raise ValueError("Use the Sentry organization and project slugs or IDs")
        if not re.fullmatch(r"[0-9]{1,10}", monitor) or not 1 <= int(monitor) <= 2_147_483_647:
            raise ValueError("PULSEGUARD_SENTRY_MONITOR_ID must be a valid PulseGuard monitor ID")
        if host is None:
            raise ValueError("PULSEGUARD_SENTRY_REGION must be us or de")
        if not 1 <= len(service) <= 128 or not 1 <= len(environment) <= 128:
            raise ValueError("Configure a Sentry service and environment of 1 to 128 characters")
        return cls(organization, project, username, int(monitor), host, token, service, environment)


class SentryRequestError(Exception):
    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.status_code = status_code


async def fetch_project_events(
    settings: SentrySettings, *, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[list[Any], bool]:
    url = f"{settings.host}/api/0/projects/{settings.organization}/{settings.project}/events/"
    params = {"statsPeriod": "24h"}
    events: list[Any] = []
    seen_cursors: set[str] = set()

    try:
        async with (
            asyncio.timeout(20),
            httpx.AsyncClient(
                headers={"Authorization": f"Bearer {settings.token}"},
                follow_redirects=False,
                timeout=5.0,
                transport=transport,
            ) as client,
        ):
            for _ in range(MAX_PAGES):
                response = await client.get(url, params=params)
                events.extend(read_event_page(response))
                next_link = response.links.get("next")
                if not next_link or next_link.get("results") == "false":
                    return events, False

                # Use the cursor on the original project URL so the bearer token stays on that host.
                cursor = httpx.URL(next_link["url"]).params.get("cursor")
                if not cursor or cursor in seen_cursors:
                    raise SentryRequestError("Sentry returned an invalid pagination cursor")
                seen_cursors.add(cursor)
                params["cursor"] = cursor
    except (httpx.TimeoutException, TimeoutError):
        raise SentryRequestError("Sentry did not respond in time", 504) from None
    except (httpx.RequestError, httpx.InvalidURL):
        raise SentryRequestError("PulseGuard could not reach the Sentry API") from None

    return events, True


def read_event_page(response: httpx.Response) -> list[Any]:
    if response.status_code in (401, 403):
        raise SentryRequestError("Sentry rejected the read token. Check project:read and project access")
    if response.status_code == 404:
        raise SentryRequestError("Sentry project not found. Check the organization, project, and region")
    if response.status_code == 429:
        raise SentryRequestError("Sentry rate-limited the import. Try again shortly", 503)
    if response.status_code != 200:
        raise SentryRequestError("Sentry returned an unexpected response")

    try:
        page = response.json()
    except ValueError:
        raise SentryRequestError("Sentry returned invalid event data") from None
    if not isinstance(page, list):
        raise SentryRequestError("Sentry returned invalid event data")
    return page


def text_field(value: Any, length: int) -> str | None:
    if not isinstance(value, str):
        return None
    return value.replace("\x00", "").strip()[:length] or None


def event_row(raw: Any, settings: SentrySettings) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    event_id = raw.get("eventID") or raw.get("id")
    timestamp = raw.get("dateCreated")
    if not isinstance(event_id, str) or not EVENT_ID.fullmatch(event_id) or not isinstance(timestamp, str):
        return None
    try:
        created_at = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    if created_at.tzinfo is None:
        return None

    metadata = raw.get("metadata")
    return {
        "monitor_id": settings.monitor_id,
        "event_id": event_id.lower(),
        "occurred_at": created_at.timestamp(),
        "title": text_field(raw.get("title"), 300) or text_field(raw.get("message"), 300) or "Sentry error",
        "exception_type": text_field(metadata.get("type"), 120) if isinstance(metadata, dict) else None,
        "issue_id": text_field(raw.get("groupID"), 32),
        "project": settings.project,
    }


def matches_identity(raw: dict[str, Any], settings: SentrySettings) -> bool:
    tags = raw.get("tags")
    if not isinstance(tags, list):
        return False
    for key, expected in (("service", settings.service), ("environment", settings.environment)):
        values = [tag.get("value") for tag in tags if isinstance(tag, dict) and tag.get("key") == key]
        if not values or any(value != expected for value in values):
            return False
    return True


async def save_project_events(
    session: AsyncSession, settings: SentrySettings, events: list[Any], has_more: bool
) -> SentrySyncRead:
    rows = {}
    skipped_invalid = skipped_unmatched = 0
    for event in events:
        row = event_row(event, settings)
        if row is None:
            skipped_invalid += 1
            continue
        if not matches_identity(event, settings):
            skipped_unmatched += 1
            continue
        row.update(service=settings.service, environment=settings.environment)
        rows.setdefault(row["event_id"], row)

    imported = verified_existing = 0
    if rows:
        # Revalidate existing rows only when the provider returns the same event with matching tags.
        verified = await session.scalars(
            update(SentryEvent)
            .where(
                SentryEvent.monitor_id == settings.monitor_id,
                SentryEvent.project == settings.project,
                SentryEvent.event_id.in_(rows),
                or_(SentryEvent.service.is_(None), SentryEvent.environment.is_(None)),
            )
            .values(service=settings.service, environment=settings.environment)
            .returning(SentryEvent.id)
        )
        verified_existing = len(verified.all())
        insert = postgres_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
        statement = (
            insert(SentryEvent)
            .on_conflict_do_nothing(index_elements=[SentryEvent.monitor_id, SentryEvent.event_id])
            .returning(SentryEvent.id)
        )
        imported = len((await session.scalars(statement, list(rows.values()))).all())
        await session.commit()

    return SentrySyncRead(
        imported=imported,
        already_saved=len(rows) - imported - verified_existing,
        skipped_invalid=skipped_invalid,
        skipped_unmatched=skipped_unmatched,
        verified_existing=verified_existing,
        has_more=has_more,
    )
