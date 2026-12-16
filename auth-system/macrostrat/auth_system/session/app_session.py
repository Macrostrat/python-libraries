"""Sign-in for native apps, which cannot read the sign-in page's cookies.

The app opens `/login` in the system browser with `app_redirect` and the SHA-256
of a secret it made up (PKCE). The callback sends a one-time code to that address,
and the app swaps the code and its secret for a session at `/token`.

The refresh token is kept for as long as the app is used, and is not replaced on
each use: an app that lost the reply on a poor connection would be signed out.
"""

import hashlib
import re
import secrets
from base64 import urlsafe_b64encode
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Body, HTTPException, Response
from pydantic import BaseModel, Field

from .models import AppSession, AppSessionStore, SessionData, SessionUser, UserStore
from .settings import AuthSettings
from .tokens import create_access_token, decode_token, read_session
from .utils import call_store

CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")


class CodeGrant(BaseModel):
    grant_type: Literal["authorization_code"]
    code: str
    code_verifier: str = Field(min_length=43, max_length=128)
    # Shown to the account's owner when they review where they are signed in.
    device_name: str | None = Field(default=None, max_length=100)


class RefreshGrant(BaseModel):
    grant_type: Literal["refresh_token"]
    refresh_token: str


class Revocation(BaseModel):
    refresh_token: str


class AppToken(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    # Seconds until the access token expires.
    expires_in: int
    refresh_token: str
    user: SessionData


def check_app_request(
    settings: AuthSettings, redirect: str, challenge: str | None
) -> dict:
    """What the sign-in state carries for an app, or 400 if it is not approved."""
    if redirect not in settings.app_redirect_uris:
        raise HTTPException(status_code=400, detail="This app may not sign in here")
    if not challenge or not CHALLENGE.fullmatch(challenge):
        raise HTTPException(status_code=400, detail="A SHA-256 challenge is required")
    return {"redirect": redirect, "challenge": challenge}


def app_redirect_url(redirect: str, **params: str) -> str:
    separator = "&" if "?" in redirect else "?"
    return f"{redirect}{separator}{urlencode(params)}"


def _sha256(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def _challenge_for(verifier: str) -> str:
    return urlsafe_b64encode(_sha256(verifier)).rstrip(b"=").decode()


def add_app_routes(
    router: APIRouter,
    settings: AuthSettings,
    store: UserStore,
    sessions: AppSessionStore,
):
    def expiry() -> datetime:
        return datetime.now(timezone.utc) + timedelta(days=settings.app_session_days)

    def issue(user: SessionUser, refresh_token: str) -> AppToken:
        access_token = create_access_token(settings, user)
        return AppToken(
            access_token=access_token,
            expires_in=settings.access_token_minutes * 60,
            refresh_token=refresh_token,
            user=read_session(settings, access_token),
        )

    async def redeem_code(grant: CodeGrant) -> AppToken:
        refused = HTTPException(status_code=400, detail="Sign-in code was not accepted")
        claims = decode_token(settings, grant.code)
        if claims is None or claims.get("type") != "code":
            raise refused
        if not secrets.compare_digest(
            claims["challenge"], _challenge_for(grant.code_verifier)
        ):
            raise refused
        user: SessionUser | None = await call_store(store.get_user, claims["sub"])
        if user is None:
            raise refused
        refresh_token = secrets.token_urlsafe(32)
        created = await call_store(
            sessions.create_app_session,
            AppSession(
                id=claims["jti"],
                sub=user.sub,
                token_hash=_sha256(refresh_token).hex(),
                device_name=grant.device_name,
                expires_at=expiry(),
            ),
        )
        if not created:
            raise refused
        return issue(user, refresh_token)

    async def renew(grant: RefreshGrant) -> AppToken:
        token_hash = _sha256(grant.refresh_token).hex()
        sub = await call_store(sessions.renew_app_session, token_hash, expiry())
        if sub is None:
            raise HTTPException(status_code=401, detail="Sign in again to continue")
        # Re-read the account so a changed role takes effect within a day.
        user: SessionUser | None = await call_store(store.get_user, sub)
        if user is None:
            await call_store(sessions.end_app_session, token_hash)
            raise HTTPException(status_code=401, detail="Account not found")
        return issue(user, grant.refresh_token)

    @router.post("/token")
    async def token(
        response: Response,
        grant: Annotated[CodeGrant | RefreshGrant, Body(discriminator="grant_type")],
    ) -> AppToken:
        response.headers["Cache-Control"] = "no-store"
        if isinstance(grant, CodeGrant):
            return await redeem_code(grant)
        return await renew(grant)

    @router.post("/token/revoke")
    async def revoke(body: Revocation):
        # The same answer whether or not the session existed.
        await call_store(sessions.end_app_session, _sha256(body.refresh_token).hex())
        return {"status": "logged out"}
