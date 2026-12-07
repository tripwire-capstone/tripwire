"""Tests for the load balancer's login header (tripwire/api/identity.py)."""

import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient

from tripwire.api.app import app
from tripwire.api.identity import (INTERNAL_HEADER, INTERNAL_TOKEN, INTERNAL_USER_HEADER, AlbVerifier,
                                   cognito_logout_url, get_verifier)

ARN = "arn:aws:elasticloadbalancing:us-east-1:111122223333:loadbalancer/app/tripwire/abc"
KEY = ec.generate_private_key(ec.SECP256R1())
PUBLIC_PEM = KEY.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def b64(data):
    # The load balancer keeps the "=" padding.
    return base64.urlsafe_b64encode(data).decode()


def alb_token(claims, *, signer=ARN, key=KEY, alg="ES256"):
    header = b64(json.dumps({"alg": alg, "kid": "kid-1", "signer": signer, "typ": "JWT"}).encode())
    payload = b64(json.dumps(claims).encode())
    der = key.sign(f"{header}.{payload}".encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f"{header}.{payload}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def claims(**extra):
    return {"email": "Owner@Example.com", "sub": "abc", "exp": int(time.time()) + 60, **extra}


@pytest.fixture
def verifier():
    asked = []

    def fetch(region, kid):
        asked.append((region, kid))
        return PUBLIC_PEM

    v = AlbVerifier("us-east-1", ARN, fetch_key=fetch)
    v.asked = asked
    return v


def test_a_good_token_gives_the_lowercased_email(verifier):
    token = alb_token(claims())
    assert "=" in token  # padded, as the load balancer sends it
    assert verifier.email(token) == "owner@example.com"
    assert verifier.asked == [("us-east-1", "kid-1")]


def test_another_load_balancer_is_refused(verifier):
    with pytest.raises(ValueError, match="another load balancer"):
        verifier.email(alb_token(claims(), signer=ARN + "x"))


def test_a_token_signed_with_another_key_is_refused(verifier):
    with pytest.raises(ValueError, match="bad signature"):
        verifier.email(alb_token(claims(), key=ec.generate_private_key(ec.SECP256R1())))


def test_a_changed_payload_is_refused(verifier):
    header, _, signature = alb_token(claims()).split(".")
    forged = b64(json.dumps(claims(email="someone@else.com")).encode())
    with pytest.raises(ValueError, match="bad signature"):
        verifier.email(f"{header}.{forged}.{signature}")


def test_an_expired_token_is_refused(verifier):
    with pytest.raises(ValueError, match="expired"):
        verifier.email(alb_token(claims(exp=int(time.time()) - 1)))


def test_other_algorithms_are_refused(verifier):
    with pytest.raises(ValueError, match="algorithm"):
        verifier.email(alb_token(claims(), alg="none"))


@pytest.fixture
def client():
    app.dependency_overrides[cognito_logout_url] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_me_with_login_off(client):
    app.dependency_overrides[get_verifier] = lambda: None
    assert client.get("/api/me").json() == {"auth": "off", "email": None, "dev": False, "logout": False}


def test_me_with_a_good_header(client, verifier):
    app.dependency_overrides[get_verifier] = lambda: verifier
    response = client.get("/api/me", headers={"x-amzn-oidc-data": alb_token(claims())})
    assert response.json() == {"auth": "cognito", "email": "owner@example.com", "dev": False, "logout": False}


def test_me_without_the_header_is_401(client, verifier):
    app.dependency_overrides[get_verifier] = lambda: verifier
    assert client.get("/api/me").status_code == 401


def test_the_mcp_servers_calls_act_as_the_person_it_logged_in(client, verifier):
    app.dependency_overrides[get_verifier] = lambda: verifier
    response = client.get("/api/me", headers={INTERNAL_HEADER: INTERNAL_TOKEN,
                                              INTERNAL_USER_HEADER: " Ana@Example.com "})
    assert response.json() == {"auth": "cognito", "email": "ana@example.com", "dev": False, "logout": False}


def test_the_user_header_counts_only_with_the_internal_token(client, verifier):
    app.dependency_overrides[get_verifier] = lambda: verifier
    forged = {INTERNAL_USER_HEADER: "owner@example.com"}
    assert client.get("/api/me", headers=forged).status_code == 401
    assert client.get("/api/me", headers={**forged, INTERNAL_HEADER: "guess"}).status_code == 401


def test_me_with_a_bad_header_is_401(client, verifier):
    app.dependency_overrides[get_verifier] = lambda: verifier
    response = client.get("/api/me", headers={"x-amzn-oidc-data": "not.a.token"})
    assert response.status_code == 401


# ------------------------------------------------------------------ logging out (AWS)

LOGOUT_URL = "https://pool.auth.us-east-1.amazoncognito.com/logout?client_id=abc&logout_uri=x"


def test_me_offers_logout_when_cognito_logout_is_set_up(client, verifier):
    app.dependency_overrides[get_verifier] = lambda: verifier
    app.dependency_overrides[cognito_logout_url] = lambda: LOGOUT_URL
    response = client.get("/api/me", headers={"x-amzn-oidc-data": alb_token(claims())})
    assert response.json()["logout"] is True


def test_logout_expires_the_load_balancers_cookies_and_goes_to_cognito(client):
    app.dependency_overrides[cognito_logout_url] = lambda: LOGOUT_URL
    response = client.get("/api/logout", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (302, LOGOUT_URL)
    expired = response.headers.get_list("set-cookie")
    assert [c.split("=")[0] for c in expired] == [f"AWSELBAuthSessionCookie-{i}" for i in range(4)]
    assert all("Max-Age=0" in c and "Path=/" in c and "Secure" in c for c in expired)


def test_logout_is_not_found_when_not_set_up(client):
    assert client.get("/api/logout", follow_redirects=False).status_code == 404


def test_the_logout_url_is_built_from_the_environment(monkeypatch):
    monkeypatch.setenv("TRIPWIRE_COGNITO_DOMAIN", "pool.auth.us-east-1.amazoncognito.com")
    monkeypatch.setenv("TRIPWIRE_COGNITO_CLIENT_ID", "abc")
    monkeypatch.setenv("TRIPWIRE_PUBLIC_URL", "https://example.com/tripwire/")
    assert cognito_logout_url() == ("https://pool.auth.us-east-1.amazoncognito.com/logout"
                                    "?client_id=abc&logout_uri=https%3A%2F%2Fexample.com%2Ftripwire%2F")


def test_the_logout_url_is_off_without_settings(monkeypatch):
    monkeypatch.delenv("TRIPWIRE_COGNITO_DOMAIN", raising=False)
    monkeypatch.delenv("TRIPWIRE_COGNITO_CLIENT_ID", raising=False)
    assert cognito_logout_url() is None


def test_a_half_set_up_logout_is_refused(monkeypatch):
    monkeypatch.setenv("TRIPWIRE_COGNITO_DOMAIN", "pool.auth.us-east-1.amazoncognito.com")
    monkeypatch.delenv("TRIPWIRE_COGNITO_CLIENT_ID", raising=False)
    with pytest.raises(RuntimeError, match="together"):
        cognito_logout_url()


# ------------------------------------------------------------------ the pretend login (local only)

from tripwire.api.identity import dev_login_enabled, dev_login_users  # noqa: E402


@pytest.fixture
def dev_client():
    app.dependency_overrides[get_verifier] = lambda: None
    app.dependency_overrides[dev_login_enabled] = lambda: True
    app.dependency_overrides[dev_login_users] = lambda: {}
    app.dependency_overrides[cognito_logout_url] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_dev_login_needs_a_login_first(dev_client):
    assert dev_client.get("/api/dev-login").json() == {"enabled": True, "any_email": True}
    assert dev_client.get("/api/me").status_code == 401


def test_dev_login_logs_in_and_out(dev_client):
    response = dev_client.post("/api/dev-login", json={"email": " Teammate@Example.com "})
    assert response.json() == {"auth": "cognito", "email": "teammate@example.com", "dev": True, "logout": True}
    assert dev_client.get("/api/me").json() == {"auth": "cognito", "email": "teammate@example.com", "dev": True, "logout": True}
    assert dev_client.delete("/api/dev-login").status_code == 204
    assert dev_client.get("/api/me").status_code == 401


def test_dev_login_refuses_a_bad_email(dev_client):
    assert dev_client.post("/api/dev-login", json={"email": "nope"}).status_code == 422


def test_dev_login_is_off_by_default(client):
    app.dependency_overrides[get_verifier] = lambda: None
    app.dependency_overrides[dev_login_enabled] = lambda: False
    app.dependency_overrides[dev_login_users] = lambda: {}
    assert client.get("/api/dev-login").json() == {"enabled": False, "any_email": False}
    assert client.post("/api/dev-login", json={"email": "a@b.co"}).status_code == 404
    assert client.get("/api/me").json() == {"auth": "off", "email": None, "dev": False, "logout": False}


def test_dev_login_is_refused_next_to_the_load_balancer(monkeypatch):
    monkeypatch.setenv("TRIPWIRE_DEV_LOGIN", "true")
    monkeypatch.setenv("TRIPWIRE_ALB_REGION", "us-east-1")
    with pytest.raises(RuntimeError, match="local development"):
        dev_login_enabled()


def test_dev_login_with_test_users_checks_the_password(dev_client):
    app.dependency_overrides[dev_login_users] = lambda: {"ana@example.com": "pw-ana"}
    assert dev_client.get("/api/dev-login").json() == {"enabled": True, "any_email": False}
    wrong = dev_client.post("/api/dev-login", json={"email": "ana@example.com", "password": "nope"})
    assert (wrong.status_code, wrong.json()["detail"]) == (401, "Incorrect username or password.")
    assert dev_client.post("/api/dev-login", json={"email": "bob@example.com", "password": "pw-ana"}).status_code == 401
    right = dev_client.post("/api/dev-login", json={"email": "Ana@Example.com", "password": "pw-ana"})
    assert right.json()["email"] == "ana@example.com"


def test_dev_login_users_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("TRIPWIRE_DEV_LOGIN_USERS", " Ana@Example.com:pw-ana , bob@example.com:pw:with:colons,")
    assert dev_login_users() == {"ana@example.com": "pw-ana", "bob@example.com": "pw:with:colons"}
