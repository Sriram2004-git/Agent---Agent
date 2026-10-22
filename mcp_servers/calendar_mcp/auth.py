"""OAuth 2.0 authentication helper for Google Calendar API.

Handles loading, refreshing, and requesting user authorization tokens
strictly scoped to Google Calendar event management.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

logger = logging.getLogger(__name__)

CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
DEFAULT_CREDENTIALS_FILE = "credentials.json"
DEFAULT_TOKEN_FILE = "token.json"


class GoogleCalendarAuthError(Exception):
    """Base exception for Google Calendar authentication errors."""


class MissingCredentialsError(GoogleCalendarAuthError):
    """Raised when the OAuth credentials file is missing or not configured."""


class TokenRefreshError(GoogleCalendarAuthError):
    """Raised when refreshing an expired OAuth token fails."""


class AuthorizationRequiredError(GoogleCalendarAuthError):
    """Raised when interactive authorization is required but not permitted."""


def get_credentials_path() -> Path:
    """Resolve the path to the OAuth client credentials JSON file."""
    path_str = os.getenv("GOOGLE_CALENDAR_CREDENTIALS_FILE", DEFAULT_CREDENTIALS_FILE)
    return Path(path_str)


def get_token_path() -> Path:
    """Resolve the path to the stored user token JSON file."""
    path_str = os.getenv("GOOGLE_CALENDAR_TOKEN_FILE", DEFAULT_TOKEN_FILE)
    return Path(path_str)


def get_credentials(
    credentials_path: Path | str | None = None,
    token_path: Path | str | None = None,
    scopes: list[str] | None = None,
    allow_interactive: bool = False,
) -> Credentials:
    """Load or refresh Google OAuth 2.0 credentials.

    Args:
        credentials_path: Optional path to OAuth client credentials JSON.
        token_path: Optional path to stored authorized user token JSON.
        scopes: OAuth scopes. Defaults to [CALENDAR_EVENTS_SCOPE].
        allow_interactive: If True, launches local browser OAuth flow when
            no valid token exists. Must remain False during unit tests.

    Returns:
        A valid google.oauth2.credentials.Credentials instance.

    Raises:
        MissingCredentialsError: If credentials.json is missing.
        TokenRefreshError: If token refresh fails or was revoked.
        AuthorizationRequiredError: If initial login is needed and
            interactive authorization is disabled.
    """
    creds_file = Path(credentials_path) if credentials_path else get_credentials_path()
    token_file = Path(token_path) if token_path else get_token_path()
    target_scopes = scopes or [CALENDAR_EVENTS_SCOPE]

    creds: Credentials | None = None

    # 1. Attempt to load existing user token
    if token_file.is_file():
        try:
            creds = Credentials.from_authorized_user_file(
                str(token_file), target_scopes
            )
        except Exception as exc:
            logger.warning(
                "Failed to load existing token file at %s: %s",
                token_file.name,
                type(exc).__name__,
            )
            creds = None

    # 2. Handle expired token
    if creds and creds.expired:
        if creds.refresh_token:
            try:
                creds.refresh(Request())
                # Save refreshed token without logging sensitive contents
                token_file.write_text(creds.to_json(), encoding="utf-8")
            except Exception as exc:
                raise TokenRefreshError(
                    "Failed to refresh expired Google Calendar OAuth token: "
                    f"{type(exc).__name__}. The token may have been revoked or "
                    "expired. Re-authorization is required."
                ) from exc
        else:
            raise TokenRefreshError(
                "Stored Google Calendar OAuth token is expired and lacks a "
                "refresh token. Re-authorization is required."
            )

    # 3. Return credentials if valid
    if creds and creds.valid:
        return creds

    # 4. If credentials file is missing, fail with actionable error
    if not creds_file.is_file():
        raise MissingCredentialsError(
            f"Google Calendar OAuth credentials file not found at '{creds_file}'. "
            "Please configure GOOGLE_CALENDAR_CREDENTIALS_FILE or place "
            "'credentials.json' in the project root."
        )

    # 5. Handle initial authorization
    if not allow_interactive:
        raise AuthorizationRequiredError(
            "Initial Google Calendar authorization required, but interactive "
            "authorization is disabled. Run the manual authorization workflow "
            "to generate your token file."
        )

    # 6. Launch local development server loopback flow
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(str(creds_file), target_scopes)
        creds = flow.run_local_server(port=0)
        token_file.write_text(creds.to_json(), encoding="utf-8")
        return creds
    except Exception as exc:
        raise GoogleCalendarAuthError(
            f"Interactive authorization failed: {type(exc).__name__}: {exc}"
        ) from exc


def get_calendar_service(
    credentials: Credentials | None = None,
    credentials_path: Path | str | None = None,
    token_path: Path | str | None = None,
    allow_interactive: bool = False,
) -> Any:
    """Build and return an authorized Google Calendar API v3 service resource.

    Args:
        credentials: Optional pre-configured Credentials instance.
        credentials_path: Path to credentials file if loading anew.
        token_path: Path to token file if loading anew.
        allow_interactive: Whether interactive browser authorization is permitted.

    Returns:
        Google Calendar Resource object.
    """
    creds = credentials or get_credentials(
        credentials_path=credentials_path,
        token_path=token_path,
        allow_interactive=allow_interactive,
    )
    return build("calendar", "v3", credentials=creds, cache_discovery=False)
