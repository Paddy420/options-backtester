import os
import base64
import hmac
import hashlib
import secrets
from typing import Optional, Tuple
from starlette.datastructures import Headers
from starlette.responses import Response

BASIC_AUTH_USER = os.getenv("BASIC_AUTH_USER", os.getenv("BASIC_AUTH_USERNAME", "admin"))
BASIC_AUTH_PASSWORD = os.getenv("BASIC_AUTH_PASSWORD", os.getenv("APP_PASSWORD", "options2026"))
BASIC_AUTH_ENABLED = os.getenv("BASIC_AUTH_ENABLED", "true").strip().lower() not in ("0", "false", "no", "disabled")

COOKIE_SECRET = os.getenv("AUTH_SECRET", f"{BASIC_AUTH_USER}:{BASIC_AUTH_PASSWORD}:options_backtester_salt")
COOKIE_NAME = "options_backtester_auth"


def get_auth_token() -> str:
    """Generate deterministic HMAC signature for valid session based on user/pass."""
    key = COOKIE_SECRET.encode("utf-8")
    msg = f"{BASIC_AUTH_USER}:{BASIC_AUTH_PASSWORD}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_credentials(user: str, pwd: str) -> bool:
    """Secure constant-time comparison of username and password."""
    return secrets.compare_digest(user, BASIC_AUTH_USER) and secrets.compare_digest(pwd, BASIC_AUTH_PASSWORD)


def verify_auth_token(token: Optional[str]) -> bool:
    """Secure constant-time comparison of session cookie token."""
    if not token:
        return False
    return secrets.compare_digest(token, get_auth_token())


def parse_basic_auth_header(auth_header: Optional[str]) -> Optional[Tuple[str, str]]:
    """Parse HTTP Basic authorization header."""
    if not auth_header or not auth_header.startswith("Basic "):
        return None
    try:
        encoded = auth_header[6:].strip()
        decoded = base64.b64decode(encoded).decode("utf-8")
        if ":" not in decoded:
            return None
        username, password = decoded.split(":", 1)
        return username, password
    except Exception:
        return None


def parse_cookie_header(cookie_header: Optional[str]) -> dict:
    """Parse HTTP Cookie header into key-value dictionary."""
    if not cookie_header:
        return {}
    cookies = {}
    for item in cookie_header.split(";"):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            cookies[k.strip()] = v.strip()
    return cookies


class BasicAuthASGIMiddleware:
    """
    Pure ASGI middleware protecting HTTP routes, static assets, and WebSockets.
    Exempts:
      - /api/health (Dokploy / container health checks)
      - OPTIONS requests (CORS preflights)
    Authenticates via:
      1. HTTP Basic Authorization header (standard browser modal dialog)
      2. Session Cookie (`options_backtester_auth`)
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not BASIC_AUTH_ENABLED:
            await self.app(scope, receive, send)
            return

        scope_type = scope.get("type")

        if scope_type == "http":
            path = scope.get("path", "")
            method = scope.get("method", "GET")

            # Health check exemption for Dokploy / container monitoring
            if path == "/api/health":
                await self.app(scope, receive, send)
                return

            # Allow CORS preflight requests
            if method == "OPTIONS":
                await self.app(scope, receive, send)
                return

            headers = Headers(scope=scope)
            is_authenticated = False

            # 1. Check Authorization Header
            auth_header = headers.get("authorization")
            creds = parse_basic_auth_header(auth_header)
            if creds and verify_credentials(creds[0], creds[1]):
                is_authenticated = True

            # 2. Check Session Cookie
            if not is_authenticated:
                cookies = parse_cookie_header(headers.get("cookie"))
                cookie_val = cookies.get(COOKIE_NAME)
                if verify_auth_token(cookie_val):
                    is_authenticated = True

            if not is_authenticated:
                # Return 401 with standard Basic Auth challenge
                response = Response(
                    content="401 Unauthorized: Valid credentials required.",
                    status_code=401,
                    headers={
                        "WWW-Authenticate": 'Basic realm="Options Backtester", charset="UTF-8"',
                        "Content-Type": "text/plain; charset=utf-8"
                    }
                )
                await response(scope, receive, send)
                return

            # If user is authenticated, attach session cookie if not already set
            is_https = (
                scope.get("scheme") == "https"
                or headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
            )
            async def send_wrapper(message):
                if message["type"] == "http.response.start":
                    res_headers = list(message.get("headers", []))
                    has_cookie = any(h[0].lower() == b"set-cookie" and COOKIE_NAME.encode() in h[1] for h in res_headers)
                    if not has_cookie:
                        token = get_auth_token()
                        secure_attr = "; Secure" if is_https else ""
                        cookie_hdr = f"{COOKIE_NAME}={token}; Path=/; SameSite=Lax; HttpOnly{secure_attr}"
                        res_headers.append((b"set-cookie", cookie_hdr.encode("latin-1")))
                    message["headers"] = res_headers
                await send(message)

            await self.app(scope, receive, send_wrapper)
            return

        elif scope_type == "websocket":
            headers = Headers(scope=scope)
            is_authenticated = False

            # Check 1: Authorization Header
            auth_header = headers.get("authorization")
            creds = parse_basic_auth_header(auth_header)
            if creds and verify_credentials(creds[0], creds[1]):
                is_authenticated = True

            # Check 2: Session Cookie
            if not is_authenticated:
                cookies = parse_cookie_header(headers.get("cookie"))
                cookie_val = cookies.get(COOKIE_NAME)
                if verify_auth_token(cookie_val):
                    is_authenticated = True

            # Check 3: Query parameter (e.g. ?auth_token=...)
            if not is_authenticated:
                query_string = scope.get("query_string", b"").decode("utf-8")
                if query_string:
                    for param in query_string.split("&"):
                        if "=" in param:
                            k, v = param.split("=", 1)
                            if k in ("auth", "token", "auth_token") and verify_auth_token(v):
                                is_authenticated = True
                                break

            if not is_authenticated:
                # Reject WebSocket connection with policy violation code 1008
                await send({"type": "websocket.close", "code": 1008})
                return

            await self.app(scope, receive, send)
            return

        # Lifespan or other ASGI scopes
        await self.app(scope, receive, send)
