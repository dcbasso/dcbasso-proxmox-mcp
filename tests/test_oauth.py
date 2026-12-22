"""
End-to-end tests for the single-owner OAuth provider (oauth.py), driven
through the real MCP SDK routes (discovery, /register, /authorize, /token,
/revoke) plus our /login page, over httpx's ASGI transport.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import time
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.fastmcp import FastMCP

from proxmox_mcp.oauth import (
    OAuthConfigError,
    OAuthEnv,
    OwnerOAuthProvider,
    hash_password,
    load_oauth_env,
    totp_code,
    totp_match,
    verify_password,
)

ISSUER = "http://localhost:8080"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
PASSWORD = "correct horse battery staple"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
STATIC = "s" * 64
PW_HASH = hash_password(PASSWORD)  # scrypt is slow: compute once


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


def current_code(clock: Clock) -> str:
    return totp_code(SECRET, int(clock.now // 30))


def pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def build(tmp_path, clock: Clock | None = None):
    clock = clock or Clock()
    env = OAuthEnv(public_url=ISSUER, password_hash=PW_HASH, totp_secret=SECRET,
                   state_path=str(tmp_path / "oauth.json"))
    provider = OwnerOAuthProvider(env, static_token=STATIC, clock=clock)
    server = FastMCP(
        "test", host="0.0.0.0", stateless_http=True, json_response=True,
        auth=AuthSettings(
            issuer_url=ISSUER,
            resource_server_url=ISSUER + "/mcp",
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
        ),
        auth_server_provider=provider,
    )
    server.custom_route("/login", methods=["GET", "POST"])(provider.handle_login)

    @server.tool()
    def ping() -> str:
        return "pong"

    return server.streamable_http_app(), provider, clock


@asynccontextmanager
async def running(tmp_path, clock: Clock | None = None):
    # Not a pytest fixture: the SDK session manager's task group must be
    # entered and exited in the same task as the test body.
    app, provider, clock = build(tmp_path, clock)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=ISSUER) as client:
            yield client, provider, clock


async def register(client) -> str:
    r = await client.post("/register", json={
        "redirect_uris": [CALLBACK], "client_name": "claude.ai",
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
    })
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


async def start_login(client, client_id: str, challenge: str) -> str:
    r = await client.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "st4te",
    })
    assert r.status_code == 302, r.text
    loc = urlparse(r.headers["location"])
    assert loc.path == "/login"
    return parse_qs(loc.query)["req"][0]


async def login(client, req: str, password: str, code: str):
    return await client.post("/login", data={"req": req, "password": password, "totp": code})


async def full_login(client, clock) -> tuple[str, dict]:
    client_id = await register(client)
    verifier, challenge = pkce()
    req = await start_login(client, client_id, challenge)
    r = await login(client, req, PASSWORD, current_code(clock))
    assert r.status_code == 302
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    r = await client.post("/token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
        "client_id": client_id, "code_verifier": verifier,
    })
    assert r.status_code == 200, r.text
    return client_id, r.json()


async def mcp_call(client, token: str | None):
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return await client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "t", "version": "0"}},
    })


# ---------------------------------------------------------------------------


def test_password_and_totp_primitives():
    assert verify_password(PASSWORD, PW_HASH)
    assert not verify_password("wrong", PW_HASH)
    assert not verify_password(PASSWORD, "garbage")
    # RFC 6238 test vector (SHA-1, T=59 -> 94287082, 6 digits -> 287082)
    rfc_secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp_code(rfc_secret, 59 // 30) == "287082"
    assert totp_match(rfc_secret, "287082", now=59) == 1
    assert totp_match(rfc_secret, "287082", now=59 + 90) is None
    assert totp_match(rfc_secret, "abc", now=59) is None


def test_env_validation():
    assert load_oauth_env({}) is None
    with pytest.raises(OAuthConfigError, match="partially"):
        load_oauth_env({"MCP_PUBLIC_URL": "https://x.example"})
    full = {"MCP_PUBLIC_URL": "http://mcp.example.com", "MCP_OWNER_PASSWORD_HASH": PW_HASH,
            "MCP_TOTP_SECRET": SECRET}
    with pytest.raises(OAuthConfigError, match="https"):
        load_oauth_env(full)
    with pytest.raises(OAuthConfigError, match="root"):
        load_oauth_env({**full, "MCP_PUBLIC_URL": "https://mcp.example.com/sse"})
    with pytest.raises(OAuthConfigError, match="scrypt"):
        load_oauth_env({**full, "MCP_PUBLIC_URL": "https://mcp.example.com",
                        "MCP_OWNER_PASSWORD_HASH": "plain"})
    ok = load_oauth_env({**full, "MCP_PUBLIC_URL": "https://mcp.example.com/"})
    assert ok.public_url == "https://mcp.example.com"
    assert CALLBACK in ok.redirect_uris


async def test_discovery_and_unauthenticated(tmp_path):
    async with running(tmp_path) as (client, _, _):
        r = await client.get("/.well-known/oauth-authorization-server")
        assert r.status_code == 200
        assert r.json()["issuer"].rstrip("/") == ISSUER
        r = await client.get("/.well-known/oauth-protected-resource/mcp")
        assert r.status_code == 200
        r = await mcp_call(client, None)
        assert r.status_code == 401
        assert "resource_metadata" in r.headers["www-authenticate"]
        assert (await mcp_call(client, "not-a-token")).status_code == 401


async def test_register_rejects_foreign_redirect(tmp_path):
    async with running(tmp_path) as (client, _, _):
        r = await client.post("/register", json={
            "redirect_uris": ["https://evil.example/cb"], "token_endpoint_auth_method": "none"})
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_redirect_uri"


async def test_full_flow_refresh_and_revoke(tmp_path):
    async with running(tmp_path) as (client, provider, clock):
        client_id, tokens = await full_login(client, clock)
        assert tokens["expires_in"] == 3600
        assert (await mcp_call(client, tokens["access_token"])).status_code == 200

        # refresh rotates both tokens
        r = await client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                              "refresh_token": tokens["refresh_token"]})
        assert r.status_code == 200, r.text
        new = r.json()
        assert (await mcp_call(client, tokens["access_token"])).status_code == 401
        r = await client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                              "refresh_token": tokens["refresh_token"]})
        assert r.status_code == 400
        assert (await mcp_call(client, new["access_token"])).status_code == 200

        # revoke kills the pair
        r = await client.post("/revoke", data={"token": new["refresh_token"], "client_id": client_id,
                                                    "client_secret": ""})
        assert r.status_code == 200
        assert (await mcp_call(client, new["access_token"])).status_code == 401


async def test_access_token_expires(tmp_path):
    async with running(tmp_path) as (client, _, clock):
        _, tokens = await full_login(client, clock)
        clock.now += 3601
        assert (await mcp_call(client, tokens["access_token"])).status_code == 401


async def test_code_single_use_and_pkce(tmp_path):
    async with running(tmp_path) as (client, _, clock):
        client_id = await register(client)
        verifier, challenge = pkce()
        req = await start_login(client, client_id, challenge)
        r = await login(client, req, PASSWORD, current_code(clock))
        code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
        assert parse_qs(urlparse(r.headers["location"]).query)["state"] == ["st4te"]
        base = {"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                "client_id": client_id}
        r = await client.post("/token", data={**base, "code_verifier": "x" * 50})
        assert r.status_code == 400
        assert (await client.post("/token", data={**base, "code_verifier": verifier})).status_code == 200
        assert (await client.post("/token", data={**base, "code_verifier": verifier})).status_code == 400


async def test_login_rejects_wrong_factors_and_replay(tmp_path):
    async with running(tmp_path) as (client, _, clock):
        client_id = await register(client)
        _, challenge = pkce()
        req = await start_login(client, client_id, challenge)
        assert (await login(client, req, "wrong password", current_code(clock))).status_code == 401
        assert (await login(client, req, PASSWORD, "000000" if current_code(clock) != "000000"
                            else "111111")).status_code == 401
        assert (await login(client, req, PASSWORD, current_code(clock))).status_code == 302
        # the request id is consumed
        assert (await login(client, req, PASSWORD, current_code(clock))).status_code == 400
        # same TOTP code cannot be reused for another login
        req2 = await start_login(client, client_id, challenge)
        assert (await login(client, req2, PASSWORD, current_code(clock))).status_code == 401


async def test_login_lockout(tmp_path):
    async with running(tmp_path) as (client, _, clock):
        client_id = await register(client)
        _, challenge = pkce()
        req = await start_login(client, client_id, challenge)
        for _ in range(5):
            assert (await login(client, req, "nope", "123456")).status_code == 401
        assert (await login(client, req, PASSWORD, current_code(clock))).status_code == 429
        clock.now += 15 * 60 + 1
        req = await start_login(client, client_id, challenge)
        assert (await login(client, req, PASSWORD, current_code(clock))).status_code == 302


async def test_login_page_escapes_and_headers(tmp_path):
    async with running(tmp_path) as (client, _, _):
        r = await client.post("/register", json={
            "redirect_uris": [CALLBACK], "client_name": "<script>x</script>",
            "token_endpoint_auth_method": "none"})
        client_id = r.json()["client_id"]
        _, challenge = pkce()
        req = await start_login(client, client_id, challenge)
        r = await client.get("/login", params={"req": req})
        assert r.status_code == 200
        assert "<script>" not in r.text and "&lt;script&gt;" in r.text
        assert r.headers["x-frame-options"] == "DENY"
        assert "no-store" in r.headers["cache-control"]
        assert (await client.get("/login", params={"req": "bogus"})).status_code == 400


async def test_static_token_still_works(tmp_path):
    async with running(tmp_path) as (client, _, _):
        assert (await mcp_call(client, STATIC)).status_code == 200
        assert (await mcp_call(client, STATIC[:-1] + "x")).status_code == 401


async def test_state_persisted_hashed_and_private(tmp_path):
    clock = Clock()
    app, provider, _ = build(tmp_path, clock)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=ISSUER) as client:
            _, tokens = await full_login(client, clock)
    path = tmp_path / "oauth.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    raw = path.read_text()
    assert tokens["access_token"] not in raw and tokens["refresh_token"] not in raw
    # a restarted server still accepts the token
    app2, _, _ = build(tmp_path, clock)
    async with app2.router.lifespan_context(app2):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2),
                                     base_url=ISSUER) as client:
            assert (await mcp_call(client, tokens["access_token"])).status_code == 200


def test_no_secrets_in_login_html():
    # sanity: hash/secret never rendered
    from proxmox_mcp.oauth import _login_form
    body = _login_form("req", "c").body.decode()
    assert SECRET not in body and "scrypt" not in body
    assert re.search(r'name="totp"', body)


async def test_http_app_also_serves_legacy_sse_with_auth(tmp_path):
    from proxmox_mcp.server import build_http_app

    env = OAuthEnv(public_url=ISSUER, password_hash=PW_HASH, totp_secret=SECRET,
                   state_path=str(tmp_path / "oauth.json"))
    provider = OwnerOAuthProvider(env, static_token=STATIC)
    server = FastMCP(
        "test", host="0.0.0.0",
        auth=AuthSettings(issuer_url=ISSUER, resource_server_url=ISSUER + "/mcp",
                          client_registration_options=ClientRegistrationOptions(enabled=True)),
        auth_server_provider=provider,
    )
    app = build_http_app(server)
    paths = [getattr(r, "path", None) for r in app.router.routes]
    assert "/mcp" in paths and "/sse" in paths and "/messages" in paths
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=ISSUER) as client:
            assert (await client.get("/sse")).status_code == 401
            assert (await client.post("/messages/?session_id=x", json={})).status_code == 401
            assert (await mcp_call(client, None)).status_code == 401
