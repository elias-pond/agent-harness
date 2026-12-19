import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from agent_harness.api import create_app
from agent_harness.config import Settings
from agent_harness.oauth import ISSUER, SCOPES, CredentialVault
from agent_harness.providers import ProviderFailure


def test_oss_pkce_callback_validates_identity_and_rotates_encrypted_tokens(tmp_path):
    keys = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(keys.public_key()))
    public.update(kid="test-jwk", alg="RS256", use="sig")
    browser = {}
    exchanges = []

    def handle(request):
        if request.url.path.endswith("jwks.json"):
            return httpx.Response(200, json={"keys": [public]})
        assert request.url.host == "auth.openai.com"
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        exchanges.append(form)
        assert form["client_id"] == "issued-client"
        assert form["resource"] == "https://api.openai.com/v1"
        assert "client_secret" not in form
        if form["grant_type"] == "refresh_token":
            assert form["refresh_token"] == "refresh-one"
            return httpx.Response(200, json={
                "access_token": "access-two", "refresh_token": "refresh-two", "scope": SCOPES, "expires_in": 3600,
            })
        assert form["redirect_uri"] == browser["redirect_uri"]
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == browser["code_challenge"]
        now = int(time.time())
        identity = jwt.encode({
            "iss": ISSUER, "aud": "issued-client", "sub": "test-subject", "iat": now,
            "exp": now + 300, "nonce": browser["nonce"],
        }, keys, algorithm="RS256", headers={"kid": "test-jwk"})
        return httpx.Response(200, json={
            "access_token": "access-one", "refresh_token": "refresh-one", "id_token": identity,
            "scope": SCOPES, "expires_in": 3600,
        })

    config = Settings(tmp_path, tmp_path / "state", {"HARNESS_CREDENTIAL_KEY": Fernet.generate_key().decode()})
    app = create_app(config, transport=httpx.MockTransport(handle))
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        start = client.post("/auth/chatgpt/start")
        browser.update({key: values[0] for key, values in parse_qs(urlsplit(start.json()["authorization_url"]).query).items()})
        assert browser["client_id"] == "dynamic_agent_client"
        assert browser["ext_agent_host_id"].startswith("urn:uuid:")
        assert browser["code_challenge_method"] == "S256"
        callback = "/auth/chatgpt/callback"
        assert client.get(callback, params={"state": "wrong", "code": "one"}).status_code == 409
        assert exchanges == []
        params = {"state": browser["state"], "code": "one", "client_id": "issued-client"}
        completed = client.get(callback, params=params, headers={"sec-fetch-site": "cross-site"}, follow_redirects=False)
        assert completed.status_code == 303 and completed.headers["location"] == "/auth/chatgpt/connected"
        assert "no-store" in completed.headers["cache-control"]
        assert client.get(callback, params=params).status_code == 409
        assert len(exchanges) == 1
        login = app.state.inference.login
        assert login.access_token() == "access-one"
        with login.db.connection() as conn:
            credential = login.vault.get(conn, "chatgpt", "chatgpt-oauth")
            credential["expires_at"] = 1
            login.vault.put(conn, "chatgpt", "chatgpt-oauth", credential)
            ciphertext = conn.execute("SELECT ciphertext FROM credentials").fetchone()[0]
        assert b"refresh-one" not in ciphertext and b"access-one" not in ciphertext
        assert login.access_token() == "access-two"
        with login.db.connection() as conn:
            assert login.vault.get(conn, "chatgpt", "chatgpt-oauth")["refresh_token"] == "refresh-two"
        reauth = parse_qs(urlsplit(client.post("/auth/chatgpt/start").json()["authorization_url"]).query)
        assert reauth["client_id"] == ["issued-client"]
        assert reauth["ext_agent_host_id"] == [browser["ext_agent_host_id"]]


def test_vault_api_key_encryption_and_wrong_key_fail_closed(tmp_path):
    config = Settings(tmp_path, tmp_path / "state", {"HARNESS_CREDENTIAL_KEY": Fernet.generate_key().decode()})
    app = create_app(config)
    with TestClient(app, base_url="http://localhost") as client:
        endpoint = "/providers/openai/credential"
        bad = client.put(endpoint, json={"key": "do not echo"})
        assert bad.status_code == 422 and "do not echo" not in bad.text
        saved = client.put(endpoint, json={"key": "secret-test-key"})
        assert saved.status_code == 204 and "secret-test-key" not in saved.text
        service = app.state.inference
        with service.db.connection() as conn:
            assert b"secret-test-key" not in conn.execute("SELECT ciphertext FROM credentials").fetchone()[0]
            other_key = CredentialVault(service.scope, Fernet.generate_key)
            with pytest.raises(ProviderFailure, match="credential_unreadable"):
                other_key.get(conn, "openai", "api-key:openai")
        assert service.login.vault.api_key(service.db, "openai") == "secret-test-key"
