import base64
import hashlib
import hmac
import re
import secrets
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, StrictInt

from miprism_web.db import many, one, query, wire_time
from miprism_web.errors import Problem, missing
from miprism_web.settings import POLICY

router = APIRouter(prefix="/api/v1")
SESSION = "miprism_session"
OAUTH = "miprism_oauth"
CALLBACK = "/api/v1/auth/github/callback"
TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_-]{32,120}")


def secret() -> str:
    return secrets.token_urlsafe(32)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def origin_check(request: Request):
    if request.headers.get("origin") != request.app.state.settings.origin:
        raise Problem(403, "origin", "This action requires the site origin.")


def browser(db, request: Request, *, change=False, contributor=False, admin=False):
    credential = request.cookies.get(SESSION, "")
    if not TOKEN_PATTERN.fullmatch(credential):
        raise Problem(401, "sign_in", "Sign in to continue.")
    account = one(db, """
        SELECT a.*, s.csrf FROM accounts a JOIN sessions s ON s.owner_id = a.id
        WHERE s.digest = :digest AND s.expires_at > now()
    """, digest=hash_secret(credential))
    if account is None:
        raise Problem(401, "sign_in", "Sign in to continue.")
    if change:
        origin_check(request)
        if not hmac.compare_digest(account["csrf"].encode(), request.headers.get("x-csrf-token", "").encode()):
            raise Problem(403, "csrf", "The session confirmation is missing or expired.")
    if (admin and not account["admin"]) or (contributor and not account["invited"]):
        raise Problem(403, "permission", "This account lacks the required permission.")
    return account


def bearer(db, request: Request):
    scheme, _, credential = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not TOKEN_PATTERN.fullmatch(credential):
        raise Problem(401, "token", "A valid publish token is required.")
    owner = one(db, """
        SELECT a.* FROM accounts a JOIN tokens t ON t.owner_id = a.id
        WHERE t.digest = :digest AND t.revoked_at IS NULL AND t.expires_at > now()
    """, digest=hash_secret(credential))
    if owner is None:
        raise Problem(401, "token", "A valid publish token is required.")
    if not owner["invited"]:
        raise Problem(403, "permission", "This account lacks contribution access.")
    return owner


def account_information(account):
    return {
        "account_id": str(account["id"]),
        "github_login": account["login"],
        "github_id": account["github_id"],
        "can_contribute": account["invited"],
        "admin": account["admin"],
        "csrf_token": account["csrf"],
        "attribution": account["attribution"],
    }


def start_session(db, request, github_id, name):
    settings = request.app.state.settings
    current = request.cookies.get(SESSION, "")
    if TOKEN_PATTERN.fullmatch(current):
        query(db, "DELETE FROM sessions WHERE digest = :digest", digest=hash_secret(current))
    query(db, "DELETE FROM sessions WHERE expires_at < now()")
    record = one(db, """
        INSERT INTO accounts (id, github_id, login, invited, admin)
        VALUES (:id, :github_id, :name,
            :admin OR EXISTS (SELECT 1 FROM invitations WHERE github_id = :github_id), :admin)
        ON CONFLICT (github_id) DO UPDATE SET login = excluded.login,
            invited = accounts.invited OR excluded.invited,
            admin = accounts.admin OR excluded.admin
        RETURNING id
    """, id=uuid4(), github_id=github_id, name=name, admin=github_id == settings.admin_id)
    credential = secret()
    query(db, """
        INSERT INTO sessions (digest, owner_id, csrf, expires_at)
        VALUES (:digest, :owner, :csrf, now() + interval '7 days')
    """, digest=hash_secret(credential), owner=record["id"], csrf=secret())
    response = RedirectResponse("/account", 303)
    response.set_cookie(SESSION, credential, httponly=True, secure=settings.secure,
                        samesite="lax", max_age=604800)
    return response


@router.get("/auth/github")
def github_start(request: Request):
    settings = request.app.state.settings
    if not settings.github_client_id or not settings.github_client_secret:
        raise Problem(503, "oauth", "GitHub sign-in is awaiting server configuration.")
    state, verifier = secret(), secret()
    with request.app.state.engine.begin() as db:
        query(db, "DELETE FROM oauth_states WHERE expires_at < now()")
        query(db, """
            INSERT INTO oauth_states (digest, verifier, expires_at)
            VALUES (:digest, :verifier, now() + interval '10 minutes')
        """, digest=hash_secret(state), verifier=verifier)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = "https://github.com/login/oauth/authorize?" + urlencode({
        "client_id": settings.github_client_id, "redirect_uri": settings.origin + CALLBACK,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    response = RedirectResponse(url)
    response.set_cookie(OAUTH, state, httponly=True, secure=settings.secure, samesite="lax",
                        max_age=600, path=CALLBACK)
    return response


@router.get("/auth/github/callback")
def github_callback(request: Request, state: str = "", code: str = ""):
    settings = request.app.state.settings
    cookie = request.cookies.get(OAUTH, "")
    if (
        not TOKEN_PATTERN.fullmatch(state) or not hmac.compare_digest(cookie.encode(), state.encode())
        or not code or len(code) > 200
    ):
        raise Problem(400, "oauth_state", "Start GitHub sign-in again.")
    with request.app.state.engine.begin() as db:
        login = one(db, """
            DELETE FROM oauth_states WHERE digest = :digest AND expires_at > now() RETURNING verifier
        """, digest=hash_secret(state))
    if login is None:
        raise Problem(400, "oauth_state", "Start GitHub sign-in again.")
    try:
        with httpx.Client(timeout=8, headers={"Accept": "application/json"}) as client:
            token = client.post("https://github.com/login/oauth/access_token", data={
                "client_id": settings.github_client_id, "client_secret": settings.github_client_secret,
                "code": code, "redirect_uri": settings.origin + CALLBACK, "code_verifier": login["verifier"],
            }).raise_for_status().json()["access_token"]
            profile = client.get("https://api.github.com/user", headers={
                "Authorization": f"Bearer {token}", "User-Agent": "miprism-web",
            }).raise_for_status().json()
        identity = profile["id"]
        name = profile["login"]
        if type(identity) is not int or not isinstance(name, str) or len(name) > 100:
            raise ValueError
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise Problem(502, "oauth", "GitHub sign-in could not be completed.") from None
    with request.app.state.engine.begin() as db:
        response = start_session(db, request, identity, name)
    response.delete_cookie(OAUTH, path=CALLBACK)
    return response


@router.post("/auth/dev")
def dev_auth(request: Request, person: str = "admin"):
    settings = request.app.state.settings
    if not settings.dev_auth:
        raise missing()
    origin_check(request)
    if person not in {"admin", "member"}:
        raise missing()
    github_id = settings.admin_id if person == "admin" else settings.admin_id + 1
    with request.app.state.engine.begin() as db:
        return start_session(db, request, github_id, f"local-{person}")


@router.get("/auth/me")
def me(request: Request):
    with request.app.state.engine.connect() as db:
        owner = bearer(db, request)
    return {
        "account_id": str(owner["id"]), "consent_version": POLICY,
        "terms_url": request.app.state.settings.origin + "/docs#publication",
    }


@router.get("/account")
def account(request: Request):
    with request.app.state.engine.connect() as db:
        return account_information(browser(db, request))


@router.post("/auth/logout")
def logout(request: Request):
    with request.app.state.engine.begin() as db:
        browser(db, request, change=True)
        query(db, "DELETE FROM sessions WHERE digest = :digest",
              digest=hash_secret(request.cookies[SESSION]))
    response = RedirectResponse("/", 303)
    response.delete_cookie(SESSION)
    return response


class TokenLabel(BaseModel):
    label: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$")


@router.get("/account/tokens")
def list_tokens(request: Request):
    with request.app.state.engine.connect() as db:
        owner = browser(db, request, contributor=True)
        rows = many(db, """
            SELECT id, label, created_at, expires_at, revoked_at FROM tokens
            WHERE owner_id = :owner ORDER BY created_at DESC LIMIT 100
        """, owner=owner["id"])
    return {"items": [dict(row) for row in rows]}


@router.post("/account/tokens", status_code=201)
def create_token(request: Request, label: TokenLabel):
    credential = "miprism_" + secret()
    with request.app.state.engine.begin() as db:
        owner = browser(db, request, contributor=True, change=True)
        query(db, "SELECT id FROM accounts WHERE id = :owner FOR UPDATE", owner=owner["id"])
        count = query(db, """
            SELECT count(*) FROM tokens
            WHERE owner_id = :owner AND revoked_at IS NULL AND expires_at > now()
        """, owner=owner["id"]).scalar_one()
        if count >= 12:
            raise Problem(429, "token_limit", "Revoke an active token before creating another.")
        row = one(db, """
            INSERT INTO tokens (id, owner_id, digest, label, expires_at)
            VALUES (:id, :owner, :digest, :label, now() + interval '90 days')
            RETURNING id, expires_at
        """, id=uuid4(), owner=owner["id"], digest=hash_secret(credential), label=label.label)
    return {"id": row["id"], "token": credential, "expires_at": wire_time(row["expires_at"])}


@router.delete("/account/tokens/{token_id}", status_code=204)
def revoke_token(request: Request, token_id: str):
    from uuid import UUID
    try:
        identifier = UUID(token_id)
    except ValueError:
        raise missing() from None
    with request.app.state.engine.begin() as db:
        owner = browser(db, request, contributor=True, change=True)
        changed = query(db, """
            UPDATE tokens SET revoked_at = coalesce(revoked_at, now())
            WHERE id = :id AND owner_id = :owner
        """, id=identifier, owner=owner["id"]).rowcount
        if not changed:
            raise missing()


class Attribution(BaseModel):
    name: str | None = Field(default=None, max_length=80, pattern=r"^[^\x00-\x1f\x7f]*$")


@router.put("/account/attribution")
def attribution(request: Request, value: Attribution):
    with request.app.state.engine.begin() as db:
        owner = browser(db, request, change=True, contributor=True)
        name = (value.name or "").strip() or None
        query(db, "UPDATE accounts SET attribution = :name WHERE id = :owner",
              name=name, owner=owner["id"])
    return {"attribution": name}


class Invitation(BaseModel):
    github_id: StrictInt = Field(gt=0, lt=2**63)


@router.post("/admin/invitations", status_code=201)
def invite(request: Request, invitation: Invitation):
    with request.app.state.engine.begin() as db:
        admin = browser(db, request, admin=True, change=True)
        query(db, """
            INSERT INTO invitations (github_id, created_by) VALUES (:github_id, :owner)
            ON CONFLICT DO NOTHING
        """, github_id=invitation.github_id, owner=admin["id"])
        query(db, "UPDATE accounts SET invited = true WHERE github_id = :github_id",
              github_id=invitation.github_id)
    return {"github_id": invitation.github_id}
