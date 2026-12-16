import secrets
from urllib.parse import urlencode

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from .app_session import add_app_routes, app_redirect_url, check_app_request
from .cookies import (
    clear_session_cookies,
    set_access_cookie,
    set_session_cookies,
    set_state_cookie,
)
from .dependencies import SessionReader
from .models import AppSessionStore, OAuthIdentity, SessionData, SessionUser, UserStore
from .settings import AuthSettings
from .tokens import (
    create_access_token,
    create_code_token,
    create_refresh_token,
    create_state_token,
    decode_token,
)
from .utils import call_store


async def fetch_identity(
    settings: AuthSettings, code: str, transport: httpx2.AsyncBaseTransport | None
) -> OAuthIdentity:
    """Exchange an authorization code for the signed-in person's identity."""
    data = {
        "grant_type": "authorization_code",
        "client_id": settings.oauth_client_id,
        "client_secret": settings.oauth_client_secret,
        "code": code,
        "redirect_uri": settings.redirect_uri,
    }
    async with httpx2.AsyncClient(transport=transport, timeout=20) as client:
        token_res = await client.post(
            settings.oauth_token_url, data=data, headers={"Accept": "application/json"}
        )
        if token_res.status_code != 200:
            raise HTTPException(status_code=400, detail="Sign-in code was not accepted")
        access_token = token_res.json().get("access_token")
        user_res = await client.get(
            settings.oauth_userinfo_url,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if user_res.status_code != 200:
            raise HTTPException(status_code=400, detail="Could not read user identity")
        info = user_res.json()

    names = [info.get("given_name"), info.get("family_name")]
    name = " ".join(n for n in names if n) or info.get("name") or ""
    return OAuthIdentity(sub=info["sub"], name=name, email=info.get("email"))


def create_auth_router(
    settings: AuthSettings,
    store: UserStore,
    *,
    prefix: str = "/auth",
    transport: httpx2.AsyncBaseTransport | None = None,
    app_sessions: AppSessionStore | None = None,
) -> APIRouter:
    """Login, callback, refresh, logout and `me` routes over a `UserStore`.

    With `app_sessions`, native apps at `settings.app_redirect_uris` can sign in
    too (see `app_session`).
    """
    router = APIRouter(prefix=prefix, tags=["auth"])
    reader = SessionReader(settings)

    def settings_for(request: Request) -> AuthSettings:
        return settings.for_host(request.headers.get("host"))

    @router.get("/login")
    async def login(
        request: Request,
        return_url: str | None = None,
        app_redirect: str | None = None,
        code_challenge: str | None = None,
    ):
        settings = settings_for(request)
        app = None
        if app_redirect is not None:
            if app_sessions is None:
                raise HTTPException(status_code=400, detail="Apps may not sign in here")
            app = check_app_request(settings, app_redirect, code_challenge)

        nonce = secrets.token_urlsafe(24)
        state = create_state_token(
            settings, nonce, settings.safe_return_url(return_url), app
        )
        params = {
            "scope": settings.oauth_scope,
            "client_id": settings.oauth_client_id,
            "response_type": "code",
            "redirect_uri": settings.redirect_uri,
            "state": state,
        }
        response = RedirectResponse(
            f"{settings.oauth_authorization_url}?{urlencode(params)}"
        )
        set_state_cookie(settings, response, nonce)
        return response

    async def identify(settings: AuthSettings, code: str | None) -> SessionUser:
        if not code:
            # The provider sends an error instead when the person declines.
            raise HTTPException(status_code=400, detail="Sign-in was not completed")
        identity = await fetch_identity(settings, code, transport)
        user: SessionUser | None = await call_store(store.resolve_user, identity)
        if user is None:
            raise HTTPException(status_code=403, detail="This account may not sign in")
        return user

    @router.get("/callback")
    async def callback(request: Request, state: str, code: str | None = None):
        settings = settings_for(request)
        claims = decode_token(settings, state)
        nonce = request.cookies.get(settings.state_cookie)
        if (
            claims is None
            or claims.get("type") != "state"
            or not nonce
            or not secrets.compare_digest(claims.get("nonce", ""), nonce)
        ):
            raise HTTPException(status_code=400, detail="Sign-in state did not match")

        app = claims.get("app")
        if app is not None:
            # The app holds the session, so the browser is given no cookies.
            try:
                user = await identify(settings, code)
                answer = {
                    "code": create_code_token(settings, user.sub, app["challenge"])
                }
            except HTTPException as err:
                # Close the sign-in page and let the app say what happened.
                answer = {"error": "access_denied", "error_description": err.detail}
            response = RedirectResponse(app_redirect_url(app["redirect"], **answer))
        else:
            user = await identify(settings, code)
            return_url = settings.safe_return_url(claims.get("return_url"))
            response = RedirectResponse(return_url)
            set_session_cookies(
                settings,
                response,
                create_access_token(settings, user),
                create_refresh_token(settings, user),
            )
        response.delete_cookie(settings.state_cookie)
        return response

    @router.post("/refresh")
    async def refresh(request: Request, response: Response):
        settings = settings_for(request)
        claims = decode_token(
            settings, request.cookies.get(settings.refresh_cookie) or ""
        )
        if claims is None or claims.get("type") != "refresh" or not claims.get("sub"):
            clear_session_cookies(settings, response)
            response.status_code = 401
            return {"detail": "Refresh token invalid"}
        # Re-read the account so a changed role takes effect within a day.
        user: SessionUser | None = await call_store(store.get_user, claims["sub"])
        if user is None:
            clear_session_cookies(settings, response)
            response.status_code = 401
            return {"detail": "Account not found"}
        set_access_cookie(settings, response, create_access_token(settings, user))
        return {"status": "refreshed"}

    @router.post("/logout")
    async def logout(request: Request, response: Response):
        settings = settings_for(request)
        clear_session_cookies(settings, response)
        return {"status": "logged out"}

    @router.get("/me")
    async def me(session: SessionData | None = Depends(reader)):
        if session is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return session

    if app_sessions is not None:
        add_app_routes(router, settings, store, app_sessions)

    return router
