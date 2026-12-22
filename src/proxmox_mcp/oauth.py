"""
oauth.py — Single-owner OAuth 2.1 authorization server for remote MCP clients.

claude.ai custom connectors only support servers with no auth or with OAuth
(discovery + dynamic client registration + authorization code with PKCE).
This module implements the provider interface from ``mcp.server.auth`` for a
single owner: the owner approves each connection on a /login page with a
password AND a TOTP code. There are no user accounts.

Security properties:
- Redirect URIs are restricted to an allowlist (claude.ai callbacks by default),
  enforced at client registration and again at /authorize.
- Password: scrypt hash. TOTP: RFC 6238 (SHA-1, 30 s, 6 digits), +-1 step,
  a code is accepted at most once (replay protection).
- /login failures are rate limited (global lockout) and every attempt is audited.
- Access tokens (1 h) and refresh tokens (30 days) are random 256-bit values.
  Only their SHA-256 hashes are persisted (state file, mode 0600). Refresh
  tokens rotate on use. Authorization codes and pending logins live in memory.
- The static MCP_AUTH_TOKEN (used by Claude Code via --header) is still
  accepted, compared in constant time.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import struct
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

if TYPE_CHECKING:
    from proxmox_mcp.audit import AuditLogger

DEFAULT_REDIRECT_URIS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
)
DEFAULT_STATE_PATH = "/var/lib/proxmox-mcp/oauth.json"

ACCESS_TTL = 3600                 # 1 hour
REFRESH_TTL = 30 * 24 * 3600      # 30 days
CODE_TTL = 300                    # 5 minutes
PENDING_TTL = 600                 # 10 minutes to complete /login
MAX_CLIENTS = 50                  # cap on dynamically registered clients
MAX_PENDING = 100

LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW = 15 * 60
LOGIN_LOCKOUT = 15 * 60

STATIC_CLIENT_ID = "static-token"


# ---------------------------------------------------------------------------
# Password hashing (scrypt) and TOTP (RFC 6238)
# ---------------------------------------------------------------------------

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1


def hash_password(password: str) -> str:
    """Return 'scrypt:N:r:p:salt:hash' (base64url, no padding)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
        maxmem=64 * 1024 * 1024, dklen=32,
    )
    return "scrypt:{}:{}:{}:{}:{}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _b64e(salt), _b64e(digest)
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split(":")
        if algo != "scrypt":
            return False
        expected = _b64d(digest)
        actual = hashlib.scrypt(
            password.encode(), salt=_b64d(salt), n=int(n), r=int(r), p=int(p),
            maxmem=64 * 1024 * 1024, dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def generate_totp_secret() -> str:
    """160-bit random secret, base32 without padding (authenticator format)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret_b32: str, counter: int, digits: int = 6) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


def totp_match(secret_b32: str, code: str, now: float | None = None,
               step: int = 30, window: int = 1) -> int | None:
    """Return the matching time-step counter, or None."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    current = int((now if now is not None else time.time()) // step)
    for counter in range(current - window, current + window + 1):
        if hmac.compare_digest(totp_code(secret_b32, counter), code):
            return counter
    return None


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class OAuthEnv:
    public_url: str
    password_hash: str
    totp_secret: str
    state_path: str = DEFAULT_STATE_PATH
    redirect_uris: tuple[str, ...] = DEFAULT_REDIRECT_URIS


class OAuthConfigError(ValueError):
    pass


def load_oauth_env(environ: dict[str, str] | None = None) -> OAuthEnv | None:
    """
    Read OAuth settings from the environment.

    Returns None when OAuth is off (none of the three required variables set).
    Raises OAuthConfigError when it is only partially configured or invalid,
    so a typo never silently disables the login.
    """
    env = os.environ if environ is None else environ
    names = ("MCP_PUBLIC_URL", "MCP_OWNER_PASSWORD_HASH", "MCP_TOTP_SECRET")
    values = {n: (env.get(n) or "").strip() for n in names}
    if not any(values.values()):
        return None
    missing = [n for n, v in values.items() if not v]
    if missing:
        raise OAuthConfigError(f"OAuth partially configured, missing: {', '.join(missing)}")

    public_url = values["MCP_PUBLIC_URL"].rstrip("/")
    parsed = urlparse(public_url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise OAuthConfigError("MCP_PUBLIC_URL must be https:// (http only for localhost)")
    if parsed.path not in ("", "/"):
        raise OAuthConfigError("MCP_PUBLIC_URL must be the site root, e.g. https://mcp.example.com")
    if not values["MCP_OWNER_PASSWORD_HASH"].startswith("scrypt:"):
        raise OAuthConfigError("MCP_OWNER_PASSWORD_HASH must be a scrypt hash from scripts/oauth_setup.py")
    try:
        totp_code(values["MCP_TOTP_SECRET"], 0)
    except (ValueError, TypeError) as e:
        raise OAuthConfigError("MCP_TOTP_SECRET is not valid base32") from e

    redirects = tuple(
        u.strip() for u in (env.get("MCP_OAUTH_REDIRECT_URIS") or "").split(",") if u.strip()
    ) or DEFAULT_REDIRECT_URIS
    for u in redirects:
        if urlparse(u).scheme != "https":
            raise OAuthConfigError(f"redirect URI must be https: {u}")

    return OAuthEnv(
        public_url=public_url,
        password_hash=values["MCP_OWNER_PASSWORD_HASH"],
        totp_secret=values["MCP_TOTP_SECRET"],
        state_path=(env.get("MCP_OAUTH_STATE") or DEFAULT_STATE_PATH).strip(),
        redirect_uris=redirects,
    )


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

@dataclass
class _Pending:
    client_id: str
    client_name: str
    params: AuthorizationParams
    expires_at: float


@dataclass
class _LoginLimiter:
    failures: list[float] = field(default_factory=list)
    locked_until: float = 0.0

    def locked(self, now: float) -> bool:
        return now < self.locked_until

    def fail(self, now: float) -> None:
        self.failures = [t for t in self.failures if now - t < LOGIN_WINDOW] + [now]
        if len(self.failures) >= LOGIN_MAX_FAILURES:
            self.locked_until = now + LOGIN_LOCKOUT
            self.failures = []

    def success(self) -> None:
        self.failures = []


class OwnerOAuthProvider:
    """OAuthAuthorizationServerProvider for a single owner (password + TOTP)."""

    def __init__(
        self,
        settings: OAuthEnv,
        audit: "AuditLogger | None" = None,
        static_token: str | None = None,
        clock=time.time,
    ) -> None:
        self.settings = settings
        self._audit = audit
        self._static_token = static_token
        self._clock = clock
        self._pending: dict[str, _Pending] = {}
        self._codes: dict[str, AuthorizationCode] = {}
        self._limiter = _LoginLimiter()
        self._last_totp_counter = -1
        self._state_path = Path(settings.state_path)
        self._state = self._load_state()

    # -- persistence ---------------------------------------------------

    def _load_state(self) -> dict:
        try:
            data = json.loads(self._state_path.read_text())
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            # Corrupt or unreadable: start empty; every client must log in again.
            data = {}
        for k in ("clients", "access", "refresh"):
            data.setdefault(k, {})
        return data

    def _save_state(self) -> None:
        self._prune()
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._state_path.parent, prefix=".oauth-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self._state, f)
            os.replace(tmp, self._state_path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _prune(self) -> None:
        now = self._clock()
        for kind in ("access", "refresh"):
            store = self._state[kind]
            for h in [h for h, t in store.items() if t["expires_at"] < now]:
                del store[h]

    def _audit_auth(self, event: str, ok: bool, **detail) -> None:
        if self._audit is not None:
            self._audit.log_auth(event, ok, **detail)

    # -- clients (dynamic registration) --------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        raw = self._state["clients"].get(client_id)
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        bad = [u for u in uris if u not in self.settings.redirect_uris]
        if not uris or bad:
            self._audit_auth("register", False, client_name=client_info.client_name,
                             redirect_uris=uris)
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description="redirect_uri not allowed by this server",
            )
        clients = self._state["clients"]
        if len(clients) >= MAX_CLIENTS:
            oldest = min(clients, key=lambda c: clients[c].get("client_id_issued_at") or 0)
            self._drop_client(oldest)
        clients[client_info.client_id] = client_info.model_dump(mode="json")
        self._save_state()
        self._audit_auth("register", True, client_id=client_info.client_id,
                         client_name=client_info.client_name)

    def _drop_client(self, client_id: str) -> None:
        self._state["clients"].pop(client_id, None)
        for kind in ("access", "refresh"):
            store = self._state[kind]
            for h in [h for h, t in store.items() if t["client_id"] == client_id]:
                del store[h]

    # -- authorization -------------------------------------------------

    async def authorize(self, client: OAuthClientInformationFull,
                        params: AuthorizationParams) -> str:
        if str(params.redirect_uri) not in self.settings.redirect_uris:
            raise AuthorizeError(error="invalid_request",
                                 error_description="redirect_uri not allowed")
        now = self._clock()
        self._pending = {k: p for k, p in self._pending.items() if p.expires_at > now}
        if len(self._pending) >= MAX_PENDING:
            raise AuthorizeError(error="temporarily_unavailable",
                                 error_description="too many pending logins")
        req_id = secrets.token_urlsafe(32)
        self._pending[req_id] = _Pending(
            client_id=client.client_id,
            client_name=client.client_name or client.client_id,
            params=params,
            expires_at=now + PENDING_TTL,
        )
        return f"{self.settings.public_url}/login?req={req_id}"

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        code = self._codes.get(authorization_code)
        if code is None or code.client_id != client.client_id:
            return None
        return code

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        # Single use: remove before issuing.
        if self._codes.pop(authorization_code.code, None) is None:
            raise TokenError(error="invalid_grant", error_description="code already used")
        token = self._issue_tokens(client.client_id, authorization_code.scopes,
                                   authorization_code.resource)
        self._audit_auth("token_issued", True, client_id=client.client_id, grant="authorization_code")
        return token

    # -- refresh -------------------------------------------------------

    async def load_refresh_token(self, client: OAuthClientInformationFull,
                                 refresh_token: str) -> RefreshToken | None:
        rec = self._state["refresh"].get(_sha256(refresh_token))
        if rec is None or rec["client_id"] != client.client_id:
            return None
        if rec["expires_at"] < self._clock():
            return None
        return RefreshToken(token=refresh_token, client_id=rec["client_id"],
                            scopes=rec["scopes"], expires_at=int(rec["expires_at"]))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull,
                                     refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        rec = self._state["refresh"].pop(_sha256(refresh_token.token), None)
        if rec is None:
            raise TokenError(error="invalid_grant", error_description="refresh token revoked")
        self._state["access"].pop(rec.get("access"), None)
        token = self._issue_tokens(client.client_id, scopes or rec["scopes"], rec.get("resource"))
        self._audit_auth("token_issued", True, client_id=client.client_id, grant="refresh_token")
        return token

    def _issue_tokens(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        now = self._clock()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        ah, rh = _sha256(access), _sha256(refresh)
        self._state["access"][ah] = {"client_id": client_id, "scopes": scopes,
                                     "expires_at": now + ACCESS_TTL, "refresh": rh,
                                     "resource": resource}
        self._state["refresh"][rh] = {"client_id": client_id, "scopes": scopes,
                                      "expires_at": now + REFRESH_TTL, "access": ah,
                                      "resource": resource}
        self._save_state()
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL,
                          scope=" ".join(scopes) or None, refresh_token=refresh)

    # -- verification / revocation -------------------------------------

    async def load_access_token(self, token: str) -> AccessToken | None:
        if self._static_token and hmac.compare_digest(token.encode(), self._static_token.encode()):
            return AccessToken(token=token, client_id=STATIC_CLIENT_ID, scopes=[])
        rec = self._state["access"].get(_sha256(token))
        if rec is None or rec["expires_at"] < self._clock():
            return None
        return AccessToken(token=token, client_id=rec["client_id"], scopes=rec["scopes"],
                           expires_at=int(rec["expires_at"]), resource=rec.get("resource"))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if token.client_id == STATIC_CLIENT_ID:
            return  # the static token is revoked by changing MCP_AUTH_TOKEN
        h = _sha256(token.token)
        access = self._state["access"].pop(h, None)
        refresh = self._state["refresh"].pop(h, None)
        if access:
            self._state["refresh"].pop(access.get("refresh"), None)
        if refresh:
            self._state["access"].pop(refresh.get("access"), None)
        if access or refresh:
            self._save_state()
            self._audit_auth("token_revoked", True, client_id=token.client_id)

    # -- /login page ---------------------------------------------------

    async def handle_login(self, request: Request) -> Response:
        if request.method == "GET":
            req_id = request.query_params.get("req", "")
            pending = self._get_pending(req_id)
            if pending is None:
                return _page("Link expirado", "<p>Este pedido de login expirou ou é inválido. "
                             "Volte ao cliente e conecte de novo.</p>", status=400)
            return _login_form(req_id, pending.client_name)

        form = await request.form()
        req_id = str(form.get("req", ""))
        password = str(form.get("password", ""))
        code = str(form.get("totp", ""))
        ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
        now = self._clock()

        pending = self._get_pending(req_id)
        if pending is None:
            return _page("Link expirado", "<p>Este pedido de login expirou ou é inválido.</p>",
                         status=400)
        if self._limiter.locked(now):
            self._audit_auth("login", False, ip=ip, reason="locked")
            return _page("Bloqueado", "<p>Muitas tentativas erradas. Tente de novo em 15 minutos.</p>",
                         status=429)

        # Always evaluate both factors.
        pw_ok = verify_password(password, self.settings.password_hash)
        counter = totp_match(self.settings.totp_secret, code, now=now)
        totp_ok = counter is not None and counter > self._last_totp_counter
        if not (pw_ok and totp_ok):
            self._limiter.fail(now)
            self._audit_auth("login", False, ip=ip, client_id=pending.client_id,
                             reason="bad credentials")
            return _login_form(req_id, pending.client_name, error=True, status=401)

        self._limiter.success()
        self._last_totp_counter = counter
        del self._pending[req_id]
        auth_code = secrets.token_urlsafe(32)
        p = pending.params
        self._codes[auth_code] = AuthorizationCode(
            code=auth_code,
            scopes=p.scopes or [],
            expires_at=now + CODE_TTL,
            client_id=pending.client_id,
            code_challenge=p.code_challenge,
            redirect_uri=p.redirect_uri,
            redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly,
            resource=p.resource,
        )
        self._codes = {k: c for k, c in self._codes.items() if c.expires_at > now}
        self._audit_auth("login", True, ip=ip, client_id=pending.client_id)
        target = construct_redirect_uri(str(p.redirect_uri), code=auth_code, state=p.state)
        return RedirectResponse(target, status_code=302, headers=_SECURITY_HEADERS)

    def _get_pending(self, req_id: str) -> _Pending | None:
        pending = self._pending.get(req_id) if req_id else None
        if pending is None or pending.expires_at < self._clock():
            return None
        return pending


_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
}


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    doc = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · proxmox-mcp</title>
<style>
body{{font-family:system-ui,sans-serif;background:#f4f4f5;color:#18181b;display:flex;
justify-content:center;padding:3rem 1rem;margin:0}}
main{{background:#fff;border:1px solid #e4e4e7;border-radius:8px;padding:2rem;max-width:22rem;width:100%}}
h1{{font-size:1.25rem;margin:0 0 1rem}}
label{{display:block;font-size:.875rem;margin:1rem 0 .25rem}}
input{{width:100%;box-sizing:border-box;padding:.6rem;font-size:1rem;border:1px solid #a1a1aa;border-radius:6px}}
button{{margin-top:1.5rem;width:100%;padding:.7rem;font-size:1rem;border:0;border-radius:6px;
background:#18181b;color:#fff;cursor:pointer}}
.err{{color:#b91c1c;font-size:.875rem}} .note{{color:#52525b;font-size:.8rem}}
</style></head><body><main><h1>{html.escape(title)}</h1>{body}</main></body></html>"""
    return HTMLResponse(doc, status_code=status, headers=_SECURITY_HEADERS)


def _login_form(req_id: str, client_name: str, error: bool = False, status: int = 200) -> HTMLResponse:
    err = '<p class="err">Senha ou código inválido.</p>' if error else ""
    body = f"""<p>Autorizar <strong>{html.escape(client_name)}</strong> a usar o proxmox-mcp.</p>
<p class="note">Só continue se foi você que acabou de clicar em conectar.</p>{err}
<form method="post" action="/login" autocomplete="off">
<input type="hidden" name="req" value="{html.escape(req_id)}">
<label for="password">Senha</label>
<input id="password" name="password" type="password" required autocomplete="current-password">
<label for="totp">Código do autenticador</label>
<input id="totp" name="totp" inputmode="numeric" pattern="[0-9 ]{{6,7}}" required autocomplete="one-time-code">
<button type="submit">Autorizar</button></form>"""
    return _page("proxmox-mcp", body, status=status)
