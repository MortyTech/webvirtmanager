"""
Authentication: session store, signed cookie, auth middleware, and the login
routes (/login, /oauth2/callback, /logout, /api/me).

The mode comes from config ([auth] mode, checked on every request so a config
reload takes effect without a restart):
  - oidc : /login redirects to the IdP (Authorization Code, PKCE for public clients)
  - local: /login shows a form for the single username/password in config.ini
  - none : no authentication at all
"""
from __future__ import annotations

import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request as StarletteRequest

from .config import get_config
from .passwords import verify_password
from .oidc import OidcClient, TokenSet, gen_code_verifier, gen_nonce, gen_state

COOKIE_NAME = "webvirt_sid"
STATE_COOKIE = "webvirt_oidc_state"  # binds the login to the browser that started it
PENDING_TTL = 600  # seconds
SESSION_TTL = 8 * 3600  # idle timeout


@dataclass
class Session:
    sid: str
    username: str
    kind: str = "oidc"  # "oidc" | "local"
    groups: list = field(default_factory=list)
    tokens: Optional[TokenSet] = None
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


class SessionStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: Dict[str, Session] = {}
        self._pending: Dict[str, dict] = {}  # state -> {verifier, nonce, ts}

    # ---- pending auth (state + PKCE verifier + nonce) --------------
    def add_pending(self, state: str, verifier: Optional[str], nonce: str) -> None:
        self._gc_pending()
        with self._lock:
            if len(self._pending) > 10000:  # bound memory if /login is hammered
                self._pending.clear()
            self._pending[state] = {"verifier": verifier, "nonce": nonce, "ts": time.time()}

    def take_pending(self, state: str) -> Optional[dict]:
        """Return {verifier, nonce} for a known, unexpired state (single use)."""
        with self._lock:
            entry = self._pending.pop(state, None)
        if not entry or time.time() - entry["ts"] > PENDING_TTL:
            return None
        return entry

    def _gc_pending(self) -> None:
        now = time.time()
        with self._lock:
            for k in [k for k, v in self._pending.items() if now - v["ts"] > PENDING_TTL]:
                self._pending.pop(k, None)

    # ---- sessions --------------------------------------------------
    def create(self, username: str, groups: list, tokens: Optional[TokenSet], kind: str = "oidc") -> Session:
        sid = secrets.token_urlsafe(32)
        s = Session(sid=sid, username=username, kind=kind, groups=groups, tokens=tokens)
        with self._lock:
            self._sessions[sid] = s
        return s

    def get(self, sid: str) -> Optional[Session]:
        with self._lock:
            s = self._sessions.get(sid)
            if not s:
                return None
            if time.time() - s.last_seen > SESSION_TTL:
                self._sessions.pop(sid, None)
                return None
            s.last_seen = time.time()
            return s

    def update(self, sid: str, tokens: TokenSet) -> None:
        with self._lock:
            s = self._sessions.get(sid)
            if s:
                s.tokens = tokens

    def destroy(self, sid: str) -> None:
        with self._lock:
            self._sessions.pop(sid, None)

    def destroy_all(self) -> None:
        with self._lock:
            self._sessions.clear()


store = SessionStore()


# ---- signed cookie ----------------------------------------------------------

def _secret() -> bytes:
    import os
    s = os.environ.get("SESSION_SECRET")
    if s:
        return s.encode("utf-8")
    return _FALLBACK_SECRET


_FALLBACK_SECRET = secrets.token_urlsafe(48).encode("utf-8")  # regenerated each process start


def _sign(sid: str) -> str:
    sig = hmac.new(_secret(), sid.encode("utf-8"), "sha256").hexdigest()
    return f"{sid}.{sig}"


def _verify(value: str) -> Optional[str]:
    if not value or "." not in value:
        return None
    sid, _, sig = value.rpartition(".")
    if not sid or not sig:
        return None
    expected = hmac.new(_secret(), sid.encode("utf-8"), "sha256").hexdigest()
    if hmac.compare_digest(sig, expected):
        return sid
    return None


def _is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    return request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"


def set_session_cookie(resp: Response, sid: str, request: Request) -> None:
    cfg = get_config()
    if cfg.auth.mode == "oidc":
        secure = cfg.oidc.redirect_url.lower().startswith("https://")
    else:
        secure = _is_https(request)
    resp.set_cookie(
        COOKIE_NAME,
        _sign(sid),
        max_age=SESSION_TTL,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(resp: Response) -> None:
    resp.delete_cookie(COOKIE_NAME, path="/")


def current_session(request: Request) -> Optional[Session]:
    val = request.cookies.get(COOKIE_NAME)
    sid = _verify(val) if val else None
    if not sid:
        return None
    s = store.get(sid)
    # A session from another auth mode (after a config reload) is not valid.
    if s is not None and s.kind != get_config().auth.mode:
        store.destroy(s.sid)
        return None
    return s


# ---- middleware -------------------------------------------------------------

# Paths that never require a session (when OIDC is enabled).
PUBLIC_PREFIXES = ("/assets/", "/static/", "/api/healthz", "/favicon.ico", "/robots.txt")
PUBLIC_EXACT = {"/login", "/oauth2/callback", "/logout", "/healthz", "/api/healthz"}


def _is_public(path: str) -> bool:
    if path in PUBLIC_EXACT:
        return True
    return path.startswith(PUBLIC_PREFIXES)


def ensure_fresh(session: Session, client: OidcClient) -> bool:
    """Refresh the access token if it's expired. Returns False if refresh failed."""
    if session.kind == "local":
        return True
    if not session.tokens:
        return False
    if not session.tokens.access_token_expired():
        return True
    if not session.tokens.refresh_token:
        return False
    try:
        new = client.refresh(session.tokens.refresh_token)
    except Exception:
        return False
    # IdP may not return a new id_token; keep the old one if absent.
    if not new.id_token and session.tokens.id_token:
        new.id_token = session.tokens.id_token
    if not new.refresh_token and session.tokens.refresh_token:
        new.refresh_token = session.tokens.refresh_token
    store.update(session.sid, new)
    session.tokens = new
    return True


class AuthMiddleware(BaseHTTPMiddleware):
    """Protects every non-public route unless auth mode is "none".

    - API paths (/api/...) → 401 JSON if unauthenticated.
    - Browser paths → 302 redirect to /login (which 302s to the IdP).
    - Expired access tokens are refreshed transparently.
    """

    async def dispatch(self, request: StarletteRequest, call_next):
        cfg = get_config()
        if cfg.auth.mode == "none":
            return await call_next(request)

        path = request.url.path
        # WebSocket paths are handled inside the WS endpoint.
        if path.startswith("/vnc/"):
            return await call_next(request)
        if _is_public(path):
            return await call_next(request)

        session = current_session(request)
        if session is not None and session.kind == "oidc":
            client = _get_client()
            if not ensure_fresh(session, client):
                store.destroy(session.sid)
                session = None
        if session is None:
            if path.startswith("/api/"):
                return JSONResponse(
                    {"detail": "unauthenticated"}, status_code=401,
                    headers={"X-Auth-Required": "1"},
                )
            return RedirectResponse("/login", status_code=302)

        request.state.session = session
        return await call_next(request)


# ---- OIDC client (built from current config, rebuilt on reload) -------------

_client: Optional[OidcClient] = None
_client_lock = threading.Lock()


def _get_client() -> OidcClient:
    global _client
    cfg = get_config()
    with _client_lock:
        if _client is None or _client.cfg is not cfg.oidc:
            _client = OidcClient(cfg.oidc)
        return _client


def reset_client() -> None:
    global _client
    with _client_lock:
        _client = None


# ---- local login: rate limiting, form, page ---------------------------------

class LoginLimiter:
    """Locks an IP out for LOCK_SECONDS after MAX_FAILS failures in WINDOW seconds."""

    MAX_FAILS = 5
    WINDOW = 300
    LOCK_SECONDS = 300

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fails: Dict[str, list] = {}
        self._locked_until: Dict[str, float] = {}

    def blocked_for(self, ip: str) -> int:
        with self._lock:
            until = self._locked_until.get(ip, 0)
            left = int(until - time.time())
            if left <= 0:
                self._locked_until.pop(ip, None)
                return 0
            return left

    def fail(self, ip: str) -> None:
        now = time.time()
        with self._lock:
            if len(self._fails) > 10000:  # bound memory under a spray of IPs
                self._fails.clear()
            recent = [t for t in self._fails.get(ip, []) if now - t < self.WINDOW]
            recent.append(now)
            if len(recent) >= self.MAX_FAILS:
                self._locked_until[ip] = now + self.LOCK_SECONDS
                recent = []
                print(f"[auth] local login LOCKED ip={ip} for {self.LOCK_SECONDS}s", flush=True)
            self._fails[ip] = recent

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)


limiter = LoginLimiter()


async def _read_form(request: Request) -> Dict[str, str]:
    """Parse an application/x-www-form-urlencoded body (no python-multipart needed)."""
    from urllib.parse import parse_qs

    body = await request.body()
    if len(body) > 8192:
        return {}
    data = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: v[0] for k, v in data.items() if v}


_PAGE_STYLE = """
  body { font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         background:#0b0b0c; color:#e5e7eb; margin:0;
         display:flex; min-height:100vh; align-items:center; justify-content:center; }
  .box { width:100%; max-width:360px; margin:24px; padding:32px; border:1px solid #27272a;
         border-radius:14px; background:#141416; box-shadow:0 10px 40px rgba(0,0,0,.5); }
  h1 { font-size:18px; margin:0 0 20px; }
  label { display:block; font-size:13px; color:#a1a1aa; margin:0 0 6px; }
  input { width:100%; box-sizing:border-box; padding:9px 11px; margin:0 0 14px;
          border:1px solid #3f3f46; border-radius:8px; background:#0b0b0c; color:#e5e7eb;
          font-size:14px; }
  input:focus { outline:2px solid #34d399; outline-offset:0; border-color:transparent; }
  button { width:100%; padding:10px; border:0; border-radius:8px; background:#059669;
           color:#fff; font-weight:600; font-size:14px; cursor:pointer; }
  button:hover { background:#047857; }
  .err { color:#f87171; font-size:13px; margin:0 0 14px; }
"""


def _local_login_page(error: str = "", status: int = 200) -> HTMLResponse:
    import html as _html

    err = f'<p class="err" role="alert">{_html.escape(error)}</p>' if error else ""
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Sign in — Webvirt</title>
<style>{_PAGE_STYLE}</style></head>
<body><form class="box" method="post" action="/login">
  <h1>Sign in to Webvirt</h1>
  {err}
  <label for="u">Username</label>
  <input id="u" name="username" autocomplete="username" required autofocus/>
  <label for="p">Password</label>
  <input id="p" name="password" type="password" autocomplete="current-password" required/>
  <button type="submit">Sign in</button>
</form></body></html>"""
    return HTMLResponse(
        status_code=status,
        content=body,
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


# ---- routes ----------------------------------------------------------------

def _message_page(title: str, message: str, status: int) -> HTMLResponse:
    """A small styled error page for the login flow. Messages are generic on
    purpose: the details go to the container log, not to the browser."""
    import html as _html
    safe = _html.escape(message)
    safe_title = _html.escape(title)
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{safe_title} — Webvirt</title>
<style>
  body {{ font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         background:#0b0b0c; color:#e5e7eb; margin:0;
         display:flex; min-height:100vh; align-items:center; justify-content:center; }}
  .box {{ max-width:540px; margin:24px; padding:32px; border:1px solid #27272a;
          border-radius:14px; background:#141416; box-shadow:0 10px 40px rgba(0,0,0,.5); }}
  h1 {{ color:#f87171; font-size:18px; margin:0 0 12px; }}
  p  {{ color:#a1a1aa; line-height:1.55; margin:0 0 14px; }}
  a  {{ color:#34d399; text-decoration:none; font-weight:600; }}
  a:hover {{ text-decoration:underline; }}
</style></head>
<body><div class="box">
  <h1>{safe_title}</h1>
  <p>{safe}</p>
  <p style="margin-top:18px"><a href="/logout">Try again / switch account</a></p>
</div></body></html>"""
    return HTMLResponse(status_code=status, content=body, headers={"Cache-Control": "no-store"})


def _login_failed(reason: str, status: int = 400) -> HTMLResponse:
    print(f"[auth] OIDC login FAILED: {reason}", flush=True)
    return _message_page(
        "Sign-in failed",
        "Sign-in could not be completed. Please try again; if it keeps failing, "
        "contact your administrator.",
        status,
    )


def mount_me_route(app: FastAPI) -> None:
    """Always register /api/me — even when OIDC is disabled, so the frontend
    can detect auth mode and hide the logout button accordingly."""

    @app.get("/api/me")
    async def me(request: Request):
        cfg = get_config()
        mode = cfg.auth.mode
        if mode == "none":
            return {"auth_enabled": False, "auth_mode": mode, "username": "anonymous", "groups": []}
        session = current_session(request)
        if not session:
            return JSONResponse(
                {"auth_enabled": True, "auth_mode": mode, "detail": "unauthenticated"},
                status_code=401,
            )
        return {
            "auth_enabled": True,
            "auth_mode": mode,
            "username": session.username,
            "groups": session.groups,
            "token_expires_at": session.tokens.expires_at if session.tokens else None,
        }


def mount_auth_routes(app: FastAPI) -> None:
    """Register /login (GET + POST), /oauth2/callback, /logout.

    Always registered; each route checks the current auth mode.
    """

    @app.get("/login")
    async def login(request: Request):
        cfg = get_config()
        if cfg.auth.mode == "none":
            return RedirectResponse("/", status_code=302)
        if cfg.auth.mode == "local":
            if current_session(request):
                return RedirectResponse("/", status_code=302)
            return _local_login_page()
        # The state cookie must be set on the same host the IdP will send the
        # browser back to, so start the login on redirect_url's host (once —
        # ?r=1 stops a loop if a proxy rewrites the Host header).
        from urllib.parse import urlparse
        target = urlparse(cfg.oidc.redirect_url)
        if (
            target.netloc
            and request.url.netloc.lower() != target.netloc.lower()
            and request.query_params.get("r") != "1"
        ):
            return RedirectResponse(f"{target.scheme}://{target.netloc}/login?r=1", status_code=302)
        client = _get_client()
        state = gen_state()
        nonce = gen_nonce()
        verifier = gen_code_verifier() if cfg.oidc.is_public else None
        try:
            url = client.build_auth_url(state, verifier, nonce)
        except Exception as e:
            return _login_failed(f"cannot reach the identity provider: {e}", 503)
        store.add_pending(state, verifier, nonce)
        resp = RedirectResponse(url, status_code=302)
        resp.set_cookie(
            STATE_COOKIE, state, max_age=PENDING_TTL, httponly=True,
            secure=cfg.oidc.redirect_url.lower().startswith("https://"),
            samesite="lax", path="/",
        )
        return resp

    @app.post("/login")
    async def login_post(request: Request):
        cfg = get_config()
        if cfg.auth.mode != "local":
            return RedirectResponse("/login", status_code=303)
        ip = request.client.host if request.client else "?"
        wait = limiter.blocked_for(ip)
        if wait:
            return _local_login_page(
                f"Too many failed attempts. Try again in {wait // 60 + 1} minute(s).", 429
            )
        form = await _read_form(request)
        username = form.get("username", "")
        password = form.get("password", "")
        user_ok = hmac.compare_digest(
            username.encode("utf-8"), cfg.auth.local_username.encode("utf-8")
        )
        # Always run the (slow) hash check so timing doesn't reveal the username.
        pw_ok = verify_password(password, cfg.auth.local_password_hash)
        if not (user_ok and pw_ok):
            limiter.fail(ip)
            print(f"[auth] local login FAILED user={username[:64]!r} ip={ip}", flush=True)
            return _local_login_page("Invalid username or password.", 401)
        limiter.reset(ip)
        print(f"[auth] local login ok user={username!r} ip={ip}", flush=True)
        session = store.create(cfg.auth.local_username, [], None, kind="local")
        resp = RedirectResponse("/", status_code=303)
        set_session_cookie(resp, session.sid, request)
        return resp

    @app.get("/oauth2/callback")
    async def callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
        cfg = get_config()
        if cfg.auth.mode != "oidc":
            return RedirectResponse("/login", status_code=302)
        if error:
            return _login_failed(f"IdP returned error={error[:100]!r} description={error_description[:300]!r}")
        if not code or not state:
            return _login_failed("callback without code/state")
        if not hmac.compare_digest(request.cookies.get(STATE_COOKIE, ""), state):
            return _login_failed("state does not match this browser's login (missing/mismatched state cookie)")
        pending = store.take_pending(state)
        if pending is None:
            return _login_failed("unknown or expired state")
        verifier = pending["verifier"]
        if cfg.oidc.is_public and not verifier:
            return _login_failed("PKCE verifier missing for public client")
        client = _get_client()
        try:
            tokens = client.exchange_code(code, verifier)
            claims = client.verify_id_token(tokens.id_token, pending["nonce"])
        except Exception as e:
            return _login_failed(str(e))
        groups = client.extract_groups(claims, tokens)
        username = client._username_from_claims(claims)

        # ---- group-based access control ----------------------------------
        # allowed_groups empty/missing = allow all authenticated users (backward
        # compatible). When non-empty, the user must be in at least one allowed
        # group; if the IdP returned no groups claim at all, deny (fail closed).
        allowed = cfg.oidc.allowed_groups
        if allowed:
            if not groups:
                print(
                    f"[auth] DENY user={username or '?'} reason=no_groups_claim "
                    f"groups_claim={cfg.oidc.groups_claim} allowed_groups={allowed}",
                    flush=True,
                )
                return _message_page(
                    "Access denied",
                    "Your account is not allowed to use this application. "
                    "Contact your administrator.",
                    403,
                )
            if not (set(groups) & set(allowed)):
                print(
                    f"[auth] DENY user={username or '?'} groups={groups} "
                    f"allowed_groups={allowed}",
                    flush=True,
                )
                return _message_page(
                    "Access denied",
                    "Your account is not allowed to use this application. "
                    "Contact your administrator.",
                    403,
                )

        print(f"[auth] OIDC login ok user={username!r} groups={groups}", flush=True)
        session = store.create(username, groups, tokens, kind="oidc")
        resp = RedirectResponse("/", status_code=302)
        set_session_cookie(resp, session.sid, request)
        resp.delete_cookie(STATE_COOKIE, path="/")
        return resp

    @app.get("/logout")
    async def logout(request: Request):
        cfg = get_config()
        session = current_session(request)
        if cfg.auth.mode != "oidc":
            if session:
                store.destroy(session.sid)
            resp = RedirectResponse("/login" if cfg.auth.mode == "local" else "/", status_code=302)
            clear_session_cookie(resp)
            return resp
        id_token_hint = ""
        if session and session.tokens:
            id_token_hint = session.tokens.id_token or ""
        if session:
            store.destroy(session.sid)
        client = _get_client()
        try:
            url = client.end_session_url(id_token_hint)
        except Exception:
            url = ""
        resp = RedirectResponse(url or "/", status_code=302)
        clear_session_cookie(resp)
        return resp
