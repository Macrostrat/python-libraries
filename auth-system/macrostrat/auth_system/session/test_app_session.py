import hashlib
from base64 import urlsafe_b64encode
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx2
from fastapi import FastAPI
from pytest import fixture, mark
from starlette.testclient import TestClient

from . import AppSession, AuthSettings, create_auth_router
from .test_session import client, provider, settings, sign_in, store

__all__ = ["client", "settings", "store"]

APP = "mapboard://signed-in"
VERIFIER = "a-secret-that-only-the-app-knows-until-it-is-redeemed"
CHALLENGE = (
    urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
)
SUB = "0000-0002-1825-0097"
LAN = "http://my-mac.local:8000"


class MemorySessions:
    def __init__(self):
        self.sessions: dict[str, AppSession] = {}

    def create_app_session(self, session: AppSession) -> bool:
        if session.id in self.sessions:
            return False
        self.sessions[session.id] = session
        return True

    async def renew_app_session(self, token_hash: str, expires_at: datetime):
        for session in self.sessions.values():
            if session.token_hash == token_hash:
                if session.expires_at < datetime.now(timezone.utc):
                    return None
                session.expires_at = expires_at
                return session.sub
        return None

    def end_app_session(self, token_hash: str):
        for session in self.sessions.values():
            if session.token_hash == token_hash:
                session.token_hash = ""


@fixture
def sessions():
    return MemorySessions()


def build(settings, store, sessions, base_url="https://maps.example.org"):
    app = FastAPI()
    transport = httpx2.MockTransport(provider)
    app.include_router(
        create_auth_router(settings, store, transport=transport, app_sessions=sessions)
    )
    return TestClient(app, base_url=base_url, follow_redirects=False)


@fixture
def app_settings(settings):
    return settings.model_copy(
        update={
            "app_redirect_uris": [APP],
            "redirect_uris": [f"{LAN}/auth/callback"],
        }
    )


@fixture
def browser(app_settings, store, sessions):
    return build(app_settings, store, sessions)


def start(browser, redirect=APP, challenge=CHALLENGE):
    params = {"app_redirect": redirect, "code_challenge": challenge}
    return browser.get("/auth/login", params=params)


def state_of(res):
    return parse_qs(urlparse(res.headers["location"]).query)["state"][0]


def finish(browser, code="good"):
    """Run the sign-in page; returns what the app's address was given."""
    params = {"state": state_of(start(browser)), "code": code}
    if code is None:
        params = {"state": params["state"], "error": "access_denied"}
    res = browser.get("/auth/callback", params=params)
    assert res.status_code == 307
    assert res.headers["location"].startswith(f"{APP}?")
    query = parse_qs(urlparse(res.headers["location"]).query)
    return {k: v[0] for k, v in query.items()}


def redeem(browser, code, verifier=VERIFIER):
    body = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "device_name": "Field iPad",
    }
    return browser.post("/auth/token", json=body)


def renew(browser, refresh_token):
    body = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    return browser.post("/auth/token", json=body)


def test_app_swaps_code_for_session(browser, sessions, app_settings):
    code = finish(browser)["code"]
    # The app holds the session; the browser is left signed out.
    assert app_settings.access_cookie not in browser.cookies
    res = redeem(browser, code)
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    token = res.json()
    assert token["user"]["name"] == "Josiah Carberry"
    assert token["expires_in"] == app_settings.access_token_minutes * 60
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    assert browser.get("/auth/me", headers=headers).json()["sub"] == SUB
    (session,) = sessions.sessions.values()
    assert session.device_name == "Field iPad"
    assert token["refresh_token"] not in session.model_dump_json()


def test_code_works_once(browser):
    code = finish(browser)["code"]
    assert redeem(browser, code).status_code == 200
    assert redeem(browser, code).status_code == 400


def test_code_needs_the_apps_secret(browser, sessions):
    code = finish(browser)["code"]
    assert redeem(browser, code, "x" * 43).status_code == 400
    assert redeem(browser, code, "short").status_code == 422
    assert sessions.sessions == {}
    # A wrong guess does not use the code up.
    assert redeem(browser, code).status_code == 200


def test_code_expires(store, sessions, app_settings):
    expired = app_settings.model_copy(update={"app_code_seconds": -1})
    browser = build(expired, store, sessions)
    assert redeem(browser, finish(browser)["code"]).status_code == 400


def test_code_is_not_a_session(browser):
    code = finish(browser)["code"]
    headers = {"Authorization": f"Bearer {code}"}
    assert browser.get("/auth/me", headers=headers).status_code == 401


def test_other_tokens_are_not_codes(browser):
    token = redeem(browser, finish(browser)["code"]).json()
    assert redeem(browser, token["access_token"]).status_code == 400
    assert redeem(browser, state_of(start(browser))).status_code == 400


@mark.parametrize(
    "redirect", ["evil://signed-in", f"{APP}.evil", f"{APP}/x", "https://evil.com", ""]
)
def test_only_approved_apps(browser, redirect):
    assert start(browser, redirect).status_code == 400


@mark.parametrize("challenge", [None, "", "short", CHALLENGE + "="])
def test_challenge_is_required(browser, challenge):
    assert start(browser, challenge=challenge).status_code == 400


def test_refusals_return_to_the_app(browser, store):
    assert finish(browser, code=None)["error"] == "access_denied"
    assert finish(browser, code="bad")["error"] == "access_denied"
    store.refused.add(SUB)
    answer = finish(browser)
    assert answer["error_description"] == "This account may not sign in"
    assert "code" not in answer


def test_renewal_rereads_the_account(browser, sessions, store):
    token = redeem(browser, finish(browser)["code"]).json()
    (session,) = sessions.sessions.values()
    before = session.expires_at
    store.users[SUB].role = "web_admin"
    res = renew(browser, token["refresh_token"])
    assert res.status_code == 200
    assert res.json()["user"]["role"] == "web_admin"
    assert res.json()["refresh_token"] == token["refresh_token"]
    assert session.expires_at > before
    del store.users[SUB]
    assert renew(browser, token["refresh_token"]).status_code == 401


def test_ended_and_expired_sessions(browser, sessions):
    token = redeem(browser, finish(browser)["code"]).json()["refresh_token"]
    assert renew(browser, "made-up").status_code == 401
    (session,) = sessions.sessions.values()
    expires_at = session.expires_at
    session.expires_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert renew(browser, token).status_code == 401
    session.expires_at = expires_at
    assert renew(browser, token).status_code == 200
    body = {"refresh_token": token}
    assert browser.post("/auth/token/revoke", json=body).status_code == 200
    assert renew(browser, token).status_code == 401


def test_apps_are_off_without_storage(client):
    assert start(client).status_code == 400
    assert renew(client, "x").status_code == 404
    assert sign_in(client).status_code == 307


def test_redirect_follows_the_host(app_settings, store, sessions):
    def redirect_uri(base_url):
        res = build(app_settings, store, sessions, base_url).get("/auth/login")
        return parse_qs(urlparse(res.headers["location"]).query)["redirect_uri"][0]

    assert redirect_uri(LAN) == f"{LAN}/auth/callback"
    assert redirect_uri("http://MY-MAC.local:8000") == f"{LAN}/auth/callback"
    # Unknown hosts get the main address; they cannot name their own.
    assert redirect_uri("https://evil.example") == app_settings.redirect_uri
    assert redirect_uri("http://my-mac.local:9999") == app_settings.redirect_uri


def test_session_works_on_a_second_host(app_settings, store, sessions):
    browser = build(app_settings, store, sessions, LAN)
    res = sign_in(browser, f"{LAN}/projects")
    assert res.headers["location"] == f"{LAN}/projects"
    # Plain http here, so the cookies must not be marked Secure.
    assert "secure" not in res.headers["set-cookie"].lower()
    assert browser.get("/auth/me").status_code == 200
    assert browser.post("/auth/refresh").status_code == 200


def test_return_url_ignores_host_case(settings):
    settings = settings.model_copy(
        update={"redirect_uri": "http://My-Mac.local:8000/auth/callback"}
    )
    assert settings.safe_return_url(f"{LAN}/projects") == f"{LAN}/projects"
    assert settings.safe_return_url("http://my-mac.local:9/x") == "/"


def test_settings_from_env():
    settings = AuthSettings.from_env(
        {
            "SECRET_KEY": "k",
            "OAUTH_CLIENT_ID": "c",
            "OAUTH_CLIENT_SECRET": "s",
            "REDIRECT_URI": "https://maps.example.org/auth/callback",
            "AUTH_REDIRECT_URIS": f"{LAN}/auth/callback, ",
            "AUTH_APP_REDIRECT_URIS": APP,
        }
    )
    assert settings.redirect_uris == [f"{LAN}/auth/callback"]
    assert settings.app_redirect_uris == [APP]
