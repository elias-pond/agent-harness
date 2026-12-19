import base64
import hashlib
import json
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field

from .db import Database
from .providers import ProviderFailure

ISSUER = "https://auth.openai.com"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
CALLBACK = "/auth/chatgpt/callback"
DYNAMIC_CLIENT = "dynamic_agent_client"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED_SCOPES = {"resource.invoke", "chatgpt.tokens.use.direct"}
UNUSABLE_TOKEN = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
}


class CredentialVault:
    """Encrypt scoped credentials using an environment or host keychain key source."""

    def __init__(self, scope: tuple[str, str], key_source: Callable[[], str | bytes | None]):
        self.scope = scope
        self.key_source = key_source

    def cipher(self) -> Fernet:
        key = self.key_source()
        if not key:
            raise ProviderFailure("credential_key_required")
        try:
            return Fernet(key)
        except (ValueError, TypeError) as exc:
            raise ProviderFailure("credential_key_invalid") from exc

    def get(self, conn: sqlite3.Connection, provider: str, key_id: str) -> dict | None:
        row = conn.execute(
            """SELECT ciphertext FROM credentials
               WHERE user_id=? AND workspace_id=? AND provider=? AND id=?""",
            (*self.scope, provider, key_id),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(self.cipher().decrypt(row["ciphertext"]))
            if payload["scope"] != [*self.scope, provider, key_id]:
                raise InvalidToken()
            return payload["secret"]
        except (InvalidToken, ValueError, TypeError, KeyError) as exc:
            raise ProviderFailure("credential_unreadable") from exc

    def put(self, conn: sqlite3.Connection, provider: str, key_id: str, value: dict) -> None:
        payload = json.dumps({"scope": [*self.scope, provider, key_id], "secret": value})
        ciphertext = self.cipher().encrypt(payload.encode())
        conn.execute(
            """INSERT INTO credentials (user_id, workspace_id, id, provider, ciphertext) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(user_id, workspace_id, id) DO UPDATE
               SET provider=excluded.provider, ciphertext=excluded.ciphertext""",
            (*self.scope, key_id, provider, ciphertext),
        )

    def api_key(self, db: Database, provider: str) -> str | None:
        with db.connection() as conn:
            stored = self.get(conn, provider, f"api-key:{provider}")
        return stored["key"] if stored else None


class Registration(BaseModel):
    client_id: str
    subject: str
    access_token: str | None = Field(default=None, repr=False)
    refresh_token: str | None = Field(default=None, repr=False)
    expires_at: int = 0


@dataclass(frozen=True)
class Attempt:
    state: str
    nonce: str
    verifier: str
    expires_at: float
    client_id: str
    subject: str | None


class ChatGPTLogin:
    def __init__(self, db: Database, vault: CredentialVault, http: httpx.Client, options: dict[str, str | None]):
        self.db, self.vault, self.http = db, vault, http
        self.scope = vault.scope
        self.client_id = options.get("HARNESS_CHATGPT_OAUTH_CLIENT_ID") or DYNAMIC_CLIENT
        self.redirect = options.get("HARNESS_CHATGPT_OAUTH_REDIRECT_URI") or f"http://127.0.0.1:8765{CALLBACK}"
        uri = urlsplit(self.redirect)
        if (uri.scheme != "http" or uri.hostname != "127.0.0.1" or not uri.port or uri.path != CALLBACK
                or uri.username or uri.password or uri.query or uri.fragment):
            raise ValueError(f"ChatGPT OAuth requires an HTTP 127.0.0.1 callback with port and path {CALLBACK}.")
        self.pending: Attempt | None = None
        self.lock = Lock()

    def _get(self, conn: sqlite3.Connection) -> Registration | None:
        data = self.vault.get(conn, "chatgpt", "chatgpt-oauth")
        return Registration.model_validate(data) if data else None

    def connected(self) -> bool:
        try:
            with self.db.connection() as conn:
                registration = self._get(conn)
                return bool(registration and registration.refresh_token)
        except ProviderFailure:
            return False

    def start(self) -> str:
        self.vault.cipher()
        with self.lock, self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            registration = self._get(conn)
            conn.execute(
                "INSERT OR IGNORE INTO oauth_hosts (user_id, workspace_id, host_id) VALUES (?, ?, ?)",
                (*self.scope, f"urn:uuid:{uuid4()}"),
            )
            host = conn.execute(
                "SELECT host_id FROM oauth_hosts WHERE user_id=? AND workspace_id=?", self.scope,
            ).fetchone()["host_id"]
            attempt = Attempt(
                secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(48),
                time.monotonic() + 600, registration.client_id if registration else self.client_id,
                registration.subject if registration else None,
            )
            self.pending = attempt
        challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest()).decode().rstrip("=")
        params = {
            "client_id": attempt.client_id, "ext_agent_host_id": host, "response_type": "code",
            "redirect_uri": self.redirect, "scope": SCOPES, "resource": RESOURCE,
            "state": attempt.state, "nonce": attempt.nonce, "code_challenge": challenge, "code_challenge_method": "S256",
        }
        if attempt.client_id == DYNAMIC_CLIENT:
            params["agent_name_hint"] = "Agent Harness"
        return f"{ISSUER}/api/accounts/authorize?{urlencode(params)}"

    def _exchange(self, fields: dict) -> dict:
        try:
            response = self.http.post(TOKEN_URL, data={**fields, "resource": RESOURCE}, timeout=4.0)
            data = response.json()
            if response.status_code >= 500 or response.status_code == 429:
                raise ProviderFailure("oauth_temporarily_unavailable", retryable=True)
            if response.status_code != 200:
                reason = "oauth_reconnect_required" if data.get("error") in UNUSABLE_TOKEN else "oauth_exchange_failed"
                raise ProviderFailure(reason)
            if not REQUIRED_SCOPES.issubset(data["scope"].split()):
                raise ProviderFailure("chatgpt_plan_scope_missing")
            if not all(isinstance(data.get(name), str) and data[name] for name in ("access_token", "refresh_token")):
                raise ValueError("Token response lacks credentials")
            if not isinstance(data["expires_in"], int) or not 1 <= data["expires_in"] <= 86400:
                raise ValueError("Invalid token expiry")
            return data
        except httpx.HTTPError as exc:
            raise ProviderFailure("oauth_temporarily_unavailable", retryable=True) from exc
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderFailure("oauth_exchange_failed") from exc

    def _identity(self, token: str, client_id: str, nonce: str) -> str:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not header.get("kid"):
                raise jwt.InvalidTokenError("Invalid signing header")
            response = self.http.get(f"{ISSUER}/.well-known/jwks.json", timeout=4.0)
            response.raise_for_status()
            keys = [key for key in response.json()["keys"] if key.get("kid") == header["kid"]]
            if len(keys) != 1 or keys[0].get("kty") != "RSA" or keys[0].get("use", "sig") != "sig":
                raise jwt.InvalidTokenError("No matching signature key")
            key = jwt.PyJWK.from_dict(keys[0], algorithm="RS256").key
            if key.key_size < 2048:
                raise jwt.InvalidTokenError("Invalid signature key")
            claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER, audience=client_id,
                                options={"require": ["iss", "aud", "sub", "iat", "exp", "nonce"]}, leeway=5)
            if not isinstance(claims["nonce"], str) or not secrets.compare_digest(claims["nonce"].encode(), nonce.encode()):
                raise jwt.InvalidTokenError("Nonce mismatch")
            if not claims["sub"].strip() or claims.get("azp", client_id) != client_id:
                raise jwt.InvalidTokenError("Invalid subject or authorized party")
            if isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and claims.get("azp") != client_id:
                raise jwt.InvalidTokenError("Missing authorized party")
            return claims["sub"]
        except (httpx.HTTPError, jwt.PyJWTError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ProviderFailure("oauth_identity_invalid") from exc

    def finish(self, state: str, code: str | None, issued_id: str | None, error: str | None) -> None:
        with self.lock:
            attempt = self.pending
            if (attempt is None or time.monotonic() > attempt.expires_at
                    or not secrets.compare_digest(attempt.state.encode(), state.encode())):
                raise ProviderFailure("oauth_state_invalid")
            self.pending = None
            if error or not code:
                raise ProviderFailure("oauth_denied")
            client_id = issued_id if attempt.client_id == DYNAMIC_CLIENT else attempt.client_id
            if not client_id or client_id == DYNAMIC_CLIENT or (issued_id and issued_id != client_id):
                raise ProviderFailure("oauth_client_invalid")
            tokens = self._exchange({
                "grant_type": "authorization_code", "client_id": client_id, "code": code,
                "code_verifier": attempt.verifier, "redirect_uri": self.redirect,
            })
            subject = self._identity(tokens.get("id_token", ""), client_id, attempt.nonce)
            if attempt.subject is not None and attempt.subject != subject:
                raise ProviderFailure("oauth_account_mismatch")
            with self.db.connection() as conn:
                self._save(conn, client_id, subject, tokens)

    def _save(self, conn: sqlite3.Connection, client_id: str, subject: str, tokens: dict) -> None:
        registration = Registration(
            client_id=client_id, subject=subject, access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"], expires_at=int(time.time()) + tokens["expires_in"],
        )
        self.vault.put(conn, "chatgpt", "chatgpt-oauth", registration.model_dump())

    def access_token(self) -> str:
        with self.db.connection() as conn:
            # Across processes, only one caller may exchange a rotating refresh token.
            conn.execute("BEGIN IMMEDIATE")
            registration = self._get(conn)
            if registration is None or not registration.refresh_token:
                raise ProviderFailure("provider_not_connected")
            if registration.access_token and registration.expires_at > time.time() + 60:
                return registration.access_token
            try:
                tokens = self._exchange({
                    "grant_type": "refresh_token", "client_id": registration.client_id,
                    "refresh_token": registration.refresh_token,
                })
            except ProviderFailure as exc:
                if exc.reason == "oauth_reconnect_required":
                    registration.access_token = registration.refresh_token = None
                    self.vault.put(conn, "chatgpt", "chatgpt-oauth", registration.model_dump())
                    conn.commit()
                raise
            self._save(conn, registration.client_id, registration.subject, tokens)
            return tokens["access_token"]
