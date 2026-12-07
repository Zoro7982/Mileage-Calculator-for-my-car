"""Lightweight Supabase Auth (Email + Google OAuth PKCE) & PostgREST client via httpx."""

from __future__ import annotations

import base64
import hashlib
import http.server
import os
import secrets
import threading
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

import httpx


class SupabaseError(RuntimeError):
    """Raised when a Supabase Auth or Database request fails."""


def _read_local_dotenv() -> dict[str, str]:
    """Read optional gitignored .env file from project root or working directory."""
    candidates = [
        Path(__file__).resolve().parent.parent / ".env",
        Path.cwd() / ".env",
    ]
    values: dict[str, str] = {}
    for env_path in candidates:
        if not env_path.is_file():
            continue
        try:
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
            if values:
                break
        except OSError:
            continue
    return values


@dataclass
class SupabaseConfig:
    """Supabase project connection settings loaded from env or gitignored .env."""

    url: str = ""
    anon_key: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.url.strip() and self.anon_key.strip())

    @property
    def base_url(self) -> str:
        return self.url.strip().rstrip("/")

    @classmethod
    def from_env(cls, fallback_url: str = "", fallback_key: str = "") -> "SupabaseConfig":
        dotenv = _read_local_dotenv()
        return cls(
            url=(
                os.environ.get("SUPABASE_URL") or dotenv.get("SUPABASE_URL") or fallback_url
            ).strip(),
            anon_key=(
                os.environ.get("SUPABASE_ANON_KEY")
                or dotenv.get("SUPABASE_ANON_KEY")
                or fallback_key
            ).strip(),
        )


@dataclass
class AuthSession:
    """Signed-in Supabase user session."""

    user_id: str
    email: str
    full_name: str
    access_token: str
    refresh_token: str = ""
    provider: str = "email"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AuthSession":
        return cls(
            user_id=str(data["user_id"]),
            email=str(data.get("email", "")),
            full_name=str(data.get("full_name", "")),
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token", "")),
            provider=str(data.get("provider", "email")),
        )


def generate_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) using S256 PKCE."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def extract_oauth_code_or_tokens(callback_url_or_code: str) -> tuple[Optional[str], Optional[dict[str, str]]]:
    """Parse either a raw PKCE auth code, a ?code=... URL, or a #access_token=... URL."""
    raw = callback_url_or_code.strip()
    if not raw:
        return None, None
    if "://" not in raw and "?" not in raw and "#" not in raw:
        return raw, None

    parsed = urllib.parse.urlparse(raw)
    qs = urllib.parse.parse_qs(parsed.query)
    if "code" in qs and qs["code"]:
        return qs["code"][0], None

    frag = urllib.parse.parse_qs(parsed.fragment)
    if "access_token" in frag and frag["access_token"]:
        return None, {
            "access_token": frag["access_token"][0],
            "refresh_token": frag.get("refresh_token", [""])[0],
        }
    return None, None


class LocalOAuthCallbackServer:
    """Ephemeral localhost HTTP server to capture Google OAuth PKCE redirects."""

    def __init__(self) -> None:
        self.code: Optional[str] = None
        self.error: Optional[str] = None
        self._event = threading.Event()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if "code" in qs and qs["code"]:
                    parent.code = qs["code"][0]
                    msg = "Sign-in successful! You can close this browser tab and return to the app."
                elif "error_description" in qs:
                    parent.error = qs["error_description"][0]
                    msg = f"Sign-in error: {parent.error}"
                else:
                    parent.error = "Missing authorization code."
                    msg = "Sign-in incomplete. You can return to the app."

                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;padding:40px;'>"
                    f"<h2>{msg}</h2></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                parent._event.set()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.redirect_uri = f"http://127.0.0.1:{self.port}/callback"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def wait_for_code(self, timeout_s: float = 180.0) -> Optional[str]:
        self._event.wait(timeout=timeout_s)
        return self.code

    def close(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except OSError:
            pass


class SupabaseClient:
    """Thin pure-HTTP Supabase Auth + PostgREST client."""

    def __init__(
        self,
        config: SupabaseConfig,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.config = config
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=15.0, transport=self._transport)

    def _require_config(self) -> None:
        if not self.config.is_configured:
            raise SupabaseError(
                "Supabase is not configured yet. Add your Supabase URL and Anon Key in Cloud Settings."
            )

    def _headers(self, access_token: Optional[str] = None, prefer: Optional[str] = None) -> dict[str, str]:
        headers = {
            "apikey": self.config.anon_key,
            "Content-Type": "application/json",
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        elif self.config.anon_key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {self.config.anon_key}"
        if prefer:
            headers["Prefer"] = prefer
        return headers

    @staticmethod
    def _parse_error(resp: httpx.Response) -> str:
        try:
            data = resp.json()
        except ValueError:
            return resp.text or f"HTTP {resp.status_code}"
        for key in ("error_description", "msg", "message", "error"):
            if data.get(key):
                return str(data[key])
        return f"HTTP {resp.status_code}"

    @staticmethod
    def _session_from_auth_payload(data: dict, provider: str = "email") -> AuthSession:
        user = data.get("user") or {}
        meta = user.get("user_metadata") or {}
        full_name = str(meta.get("full_name") or meta.get("name") or "")
        return AuthSession(
            user_id=str(user["id"]),
            email=str(user.get("email", "")),
            full_name=full_name,
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token", "")),
            provider=provider,
        )

    def _send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: Optional[dict[str, str]] = None,
        json_body: Any = None,
    ) -> httpx.Response:
        try:
            with self._client() as client:
                return client.request(
                    method, url, headers=headers, params=params, json=json_body
                )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"Network error: {exc}") from exc

    # ------------------------------------------------------------------
    # AUTHENTICATION
    # ------------------------------------------------------------------
    def sign_up_email(
        self,
        email: str,
        password: str,
        full_name: str,
    ) -> tuple[Optional[AuthSession], bool, str]:
        """Sign up with Email + Password + Name. Returns (session, confirmation_required, msg)."""
        self._require_config()
        payload = {
            "email": email.strip(),
            "password": password,
            "data": {"full_name": full_name.strip()},
        }
        resp = self._send(
            "POST",
            f"{self.config.base_url}/auth/v1/signup",
            headers=self._headers(),
            json_body=payload,
        )
        if resp.status_code >= 400:
            raise SupabaseError(self._parse_error(resp))

        data = resp.json()
        if data.get("access_token"):
            session = self._session_from_auth_payload(data, provider="email")
            return session, False, "Account created and signed in!"
        return (
            None,
            True,
            "Account created! Check your email to confirm, then sign in to sync your car & logs.",
        )

    def sign_in_email(self, email: str, password: str) -> AuthSession:
        self._require_config()
        resp = self._send(
            "POST",
            f"{self.config.base_url}/auth/v1/token?grant_type=password",
            headers=self._headers(),
            json_body={"email": email.strip(), "password": password},
        )
        if resp.status_code >= 400:
            raise SupabaseError(self._parse_error(resp))
        return self._session_from_auth_payload(resp.json(), provider="email")

    def refresh_session(self, refresh_token: str, provider: str = "email") -> AuthSession:
        self._require_config()
        resp = self._send(
            "POST",
            f"{self.config.base_url}/auth/v1/token?grant_type=refresh_token",
            headers=self._headers(),
            json_body={"refresh_token": refresh_token},
        )
        if resp.status_code >= 400:
            raise SupabaseError(self._parse_error(resp))
        return self._session_from_auth_payload(resp.json(), provider=provider)

    def build_google_oauth_url(self, redirect_to: str, code_challenge: str) -> str:
        self._require_config()
        params = urllib.parse.urlencode(
            {
                "provider": "google",
                "redirect_to": redirect_to,
                "code_challenge": code_challenge,
                "code_challenge_method": "s256",
            }
        )
        return f"{self.config.base_url}/auth/v1/authorize?{params}"

    def exchange_pkce_code(self, auth_code: str, code_verifier: str) -> AuthSession:
        self._require_config()
        resp = self._send(
            "POST",
            f"{self.config.base_url}/auth/v1/token?grant_type=pkce",
            headers=self._headers(),
            json_body={"auth_code": auth_code, "code_verifier": code_verifier},
        )
        if resp.status_code >= 400:
            raise SupabaseError(self._parse_error(resp))
        return self._session_from_auth_payload(resp.json(), provider="google")

    def fetch_user_from_token(self, access_token: str, refresh_token: str = "") -> AuthSession:
        self._require_config()
        resp = self._send(
            "GET",
            f"{self.config.base_url}/auth/v1/user",
            headers=self._headers(access_token=access_token),
        )
        if resp.status_code >= 400:
            raise SupabaseError(self._parse_error(resp))
        user = resp.json()
        meta = user.get("user_metadata") or {}
        return AuthSession(
            user_id=str(user["id"]),
            email=str(user.get("email", "")),
            full_name=str(meta.get("full_name") or meta.get("name") or ""),
            access_token=access_token,
            refresh_token=refresh_token,
            provider="google",
        )

    def sign_out(self, access_token: str) -> None:
        if not self.config.is_configured or not access_token:
            return
        try:
            self._send(
                "POST",
                f"{self.config.base_url}/auth/v1/logout",
                headers=self._headers(access_token=access_token),
            )
        except SupabaseError:
            pass

    # ------------------------------------------------------------------
    # DATABASE (POSTGREST WITH USER JWT + RLS)
    # ------------------------------------------------------------------
    def _authed_request(
        self,
        session: AuthSession,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, str]] = None,
        json_body: Any = None,
        prefer: Optional[str] = None,
    ) -> tuple[httpx.Response, AuthSession]:
        self._require_config()
        url = f"{self.config.base_url}/rest/v1/{path.lstrip('/')}"
        resp = self._send(
            method,
            url,
            headers=self._headers(access_token=session.access_token, prefer=prefer),
            params=params,
            json_body=json_body,
        )
        if resp.status_code == 401 and session.refresh_token:
            session = self.refresh_session(session.refresh_token, provider=session.provider)
            resp = self._send(
                method,
                url,
                headers=self._headers(access_token=session.access_token, prefer=prefer),
                params=params,
                json_body=json_body,
            )
        if resp.status_code >= 400:
            raise SupabaseError(self._parse_error(resp))
        return resp, session

    def upsert_profile(self, session: AuthSession, full_name: str, email: str) -> AuthSession:
        _, updated_session = self._authed_request(
            session,
            "POST",
            "profiles",
            params={"on_conflict": "id"},
            json_body={
                "id": session.user_id,
                "full_name": full_name.strip(),
                "email": email.strip(),
            },
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return updated_session

    def fetch_vehicles(self, session: AuthSession) -> tuple[list[dict], AuthSession]:
        resp, session = self._authed_request(
            session,
            "GET",
            "vehicles",
            params={"select": "*", "order": "created_at.asc"},
        )
        return resp.json(), session

    def upsert_vehicles(self, session: AuthSession, rows: list[dict]) -> AuthSession:
        if not rows:
            return session
        _, session = self._authed_request(
            session,
            "POST",
            "vehicles",
            params={"on_conflict": "id"},
            json_body=rows,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return session

    def delete_vehicle(self, session: AuthSession, vehicle_id: str) -> AuthSession:
        _, session = self._authed_request(
            session,
            "DELETE",
            "vehicles",
            params={"id": f"eq.{vehicle_id}"},
        )
        return session

    def fetch_fuel_logs(self, session: AuthSession) -> tuple[list[dict], AuthSession]:
        resp, session = self._authed_request(
            session,
            "GET",
            "fuel_logs",
            params={"select": "*", "order": "recorded_at.desc"},
        )
        return resp.json(), session

    def upsert_fuel_logs(self, session: AuthSession, rows: list[dict]) -> AuthSession:
        if not rows:
            return session
        _, session = self._authed_request(
            session,
            "POST",
            "fuel_logs",
            params={"on_conflict": "id"},
            json_body=rows,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return session

    def delete_fuel_log(self, session: AuthSession, log_id: str) -> AuthSession:
        _, session = self._authed_request(
            session,
            "DELETE",
            "fuel_logs",
            params={"id": f"eq.{log_id}"},
        )
        return session

    def clear_vehicle_logs(self, session: AuthSession, vehicle_id: str) -> AuthSession:
        _, session = self._authed_request(
            session,
            "DELETE",
            "fuel_logs",
            params={"vehicle_id": f"eq.{vehicle_id}"},
        )
        return session
