from datetime import datetime
from typing import Any, Awaitable, Protocol

from pydantic import BaseModel


class OAuthIdentity(BaseModel):
    """What the identity provider says about the person who signed in."""

    sub: str
    name: str = ""
    email: str | None = None


class SessionUser(BaseModel):
    """An application's account, reduced to what goes into a session token."""

    sub: str
    name: str = ""
    # The Postgres role PostgREST assumes for this session.
    role: str = "web_user"
    claims: dict[str, Any] = {}


class SessionData(BaseModel):
    """The claims read back out of an access token."""

    sub: str
    name: str = ""
    role: str | None = None
    claims: dict[str, Any] = {}


class UserStore(Protocol):
    """The application's account storage. Methods may be sync or async."""

    def resolve_user(
        self, identity: OAuthIdentity
    ) -> SessionUser | None | Awaitable[SessionUser | None]:
        """Find or create the account for a sign-in; None refuses it."""
        ...

    def get_user(self, sub: str) -> SessionUser | None | Awaitable[SessionUser | None]:
        """Look an account up again when a session is refreshed."""
        ...


class AppSession(BaseModel):
    """One native app's sign-in, as the application should record it."""

    # Taken from the one-time code, so a code can only ever create one session.
    id: str
    sub: str
    # SHA-256 of the refresh token; the token itself is never stored.
    token_hash: str
    device_name: str | None = None
    expires_at: datetime


class AppSessionStore(Protocol):
    """Storage for native apps' sessions. Methods may be sync or async."""

    def create_app_session(self, session: AppSession) -> bool | Awaitable[bool]:
        """Record a session; False if its `id` has been used before."""
        ...

    def renew_app_session(
        self, token_hash: str, expires_at: datetime
    ) -> str | None | Awaitable[str | None]:
        """Move an unexpired session's expiry and return its `sub`, else None."""
        ...

    def end_app_session(self, token_hash: str) -> None | Awaitable[None]:
        """Forget a session, if it exists."""
        ...
