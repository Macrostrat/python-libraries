from os import environ
from typing import Mapping
from urllib.parse import urlparse

from pydantic import BaseModel

ORCID_BASE_URL = "https://orcid.org/oauth"


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


class AuthSettings(BaseModel):
    """Everything the session system needs; no global or environment reads."""

    secret_key: str
    algorithm: str = "HS256"
    # Names the service tokens are for, so another service's tokens are refused.
    audience: str | None = None

    oauth_client_id: str
    oauth_client_secret: str
    oauth_authorization_url: str = f"{ORCID_BASE_URL}/authorize"
    oauth_token_url: str = f"{ORCID_BASE_URL}/token"
    oauth_userinfo_url: str = f"{ORCID_BASE_URL}/userinfo"
    oauth_scope: str = "openid"
    redirect_uri: str
    # Further callback addresses registered with the provider, for a service that
    # is reached under several names. A sign-in uses the one for its own host.
    redirect_uris: list[str] = []

    access_cookie: str = "access_token"
    refresh_cookie: str = "refresh_token"
    state_cookie: str = "oauth_state"
    access_token_minutes: int = 1440
    refresh_token_days: int = 7
    state_minutes: int = 10

    # Origins, besides the service's own, that a sign-in may return to.
    allowed_return_origins: list[str] = []
    default_return_url: str = "/"

    # Native apps: the addresses a sign-in may hand a one-time code to, such as
    # `mapboard://signed-in`. Matched exactly, since the address receives the code.
    app_redirect_uris: list[str] = []
    app_code_seconds: int = 60
    # Counted from the last use, not from sign-in.
    app_session_days: int = 90

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, **overrides):
        """Read the variable names Macrostrat's API v3 already uses."""
        env = environ if env is None else env
        names = {
            "secret_key": "SECRET_KEY",
            "algorithm": "JWT_ENCRYPTION_ALGORITHM",
            "audience": "JWT_AUDIENCE",
            "oauth_client_id": "OAUTH_CLIENT_ID",
            "oauth_client_secret": "OAUTH_CLIENT_SECRET",
            "oauth_authorization_url": "OAUTH_AUTHORIZATION_URL",
            "oauth_token_url": "OAUTH_TOKEN_URL",
            "oauth_userinfo_url": "OAUTH_USERINFO_URL",
            "oauth_scope": "OAUTH_SCOPE",
            "redirect_uri": "REDIRECT_URI",
        }
        values = {k: env[v] for k, v in names.items() if env.get(v)}
        origins = _split(env.get("AUTH_RETURN_ORIGINS"))
        if origins:
            values["allowed_return_origins"] = [o.rstrip("/") for o in origins]
        for key, name in (
            ("redirect_uris", "AUTH_REDIRECT_URIS"),
            ("app_redirect_uris", "AUTH_APP_REDIRECT_URIS"),
        ):
            if uris := _split(env.get(name)):
                values[key] = uris
        values.update(overrides)
        return cls(**values)

    def for_host(self, host: str | None) -> "AuthSettings":
        """These settings with the approved callback address on `host`, if there is one.

        The host only selects from the configured addresses, so a forged header
        cannot send a sign-in anywhere new.
        """
        for uri in (self.redirect_uri, *self.redirect_uris):
            if host and urlparse(uri).netloc.lower() == host.lower():
                return self.model_copy(update={"redirect_uri": uri})
        return self

    @property
    def origin(self) -> str:
        parsed = urlparse(self.redirect_uri)
        return f"{parsed.scheme}://{parsed.netloc}"

    @property
    def secure(self) -> bool:
        return urlparse(self.redirect_uri).scheme == "https"

    def safe_return_url(self, url: str | None) -> str:
        """A same-site path or an allowed origin; anything else is discarded."""
        if not url:
            return self.default_return_url
        if url.startswith("/") and not url.startswith(("//", "/\\")):
            return url
        parsed = urlparse(url)
        # Browsers lower-case host names, whatever the configuration says.
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        allowed = (self.origin, *self.allowed_return_origins)
        if origin in (o.lower() for o in allowed):
            return url
        return self.default_return_url
