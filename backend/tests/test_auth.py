from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings
from app.core.rate_limit import rate_limiter
from app.core.security import get_password_hash, verify_password


def test_signup_success(client):
    payload = {
        "email": "BrandNew@peblo.app",
        "username": "newuser",
        "password": "Password123!",
        "full_name": "New User",
    }
    resp = client.post("/api/auth/signup", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data and data["refresh_token"]
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == "brandnew@peblo.app"
    assert data["user"]["username"] == "newuser"


def test_signup_duplicate_email_case_insensitive(client):
    payload = {
        "email": "dupe@peblo.app",
        "username": "user1",
        "password": "Password123!",
    }
    resp1 = client.post("/api/auth/signup", json=payload)
    assert resp1.status_code == 201

    payload2 = {
        "email": "DUPE@peblo.app",
        "username": "user2",
        "password": "Password123!",
    }
    resp2 = client.post("/api/auth/signup", json=payload2)
    assert resp2.status_code == 400
    assert "Email already registered" in resp2.json()["detail"]


def test_signup_duplicate_username(client):
    payload1 = {
        "email": "unique1@peblo.app",
        "username": "sharedname",
        "password": "Password123!",
    }
    resp1 = client.post("/api/auth/signup", json=payload1)
    assert resp1.status_code == 201

    payload2 = {
        "email": "unique2@peblo.app",
        "username": "sharedname",
        "password": "Password123!",
    }
    resp2 = client.post("/api/auth/signup", json=payload2)
    assert resp2.status_code == 400
    assert "Username already taken" in resp2.json()["detail"]


def test_signup_short_password(client):
    payload = {
        "email": "short@peblo.app",
        "username": "shortuser",
        "password": "123",
    }
    resp = client.post("/api/auth/signup", json=payload)
    assert resp.status_code == 422


def test_login_success_and_refresh_rotation_and_reuse_detection(client):
    signup_data = {
        "email": "login@peblo.app",
        "username": "loginuser",
        "password": "SecurePassword123!",
    }
    client.post("/api/auth/signup", json=signup_data)

    login_resp = client.post(
        "/api/auth/login",
        json={"email": "LOGIN@peblo.app", "password": "SecurePassword123!"},
    )
    assert login_resp.status_code == 200
    rt1 = login_resp.json()["refresh_token"]
    assert rt1

    # Rotate refresh token
    ref_resp = client.post("/api/auth/refresh", json={"refresh_token": rt1})
    assert ref_resp.status_code == 200
    rt2 = ref_resp.json()["refresh_token"]
    assert rt2 and rt2 != rt1

    # Replay revoked rt1 -> reuse detection revokes entire family (including rt2!)
    replay_resp = client.post("/api/auth/refresh", json={"refresh_token": rt1})
    assert replay_resp.status_code == 401
    assert "reuse detected" in replay_resp.json()["detail"].lower()

    # Subsequent use of rt2 must also be rejected
    rt2_resp = client.post("/api/auth/refresh", json={"refresh_token": rt2})
    assert rt2_resp.status_code == 401


def test_logout_revokes_refresh_token(client):
    resp = client.post(
        "/api/auth/signup",
        json={"email": "logout@peblo.app", "username": "logoutuser", "password": "Password123!"},
    )
    assert resp.status_code == 201
    access = resp.json()["access_token"]
    refresh = resp.json()["refresh_token"]

    out_resp = client.post(
        "/api/auth/logout",
        json={"refresh_token": refresh},
        headers={"Authorization": f"Bearer {access}"},
    )
    assert out_resp.status_code == 204

    ref_resp = client.post("/api/auth/refresh", json={"refresh_token": refresh})
    assert ref_resp.status_code == 401


def test_login_wrong_password(client):
    signup_data = {
        "email": "wrongpass@peblo.app",
        "username": "wronguser",
        "password": "CorrectPassword123!",
    }
    client.post("/api/auth/signup", json=signup_data)

    resp = client.post(
        "/api/auth/login",
        json={"email": "wrongpass@peblo.app", "password": "WrongPassword123!"},
    )
    assert resp.status_code == 401
    assert "Invalid email or password" in resp.json()["detail"]


def test_login_nonexistent_user(client):
    resp = client.post(
        "/api/auth/login",
        json={"email": "ghost@peblo.app", "password": "GhostPassword123!"},
    )
    assert resp.status_code == 401


def test_get_current_user_me(client, user_a_headers):
    resp = client.get("/api/auth/me", headers=user_a_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["email"] == "user_a@peblo.app"
    assert data["username"] == "usera"


def test_jwt_expired_token(client):
    payload = {
        "sub": "some_user_id",
        "exp": datetime.now(timezone.utc) - timedelta(minutes=10),
        "type": "access",
    }
    expired_token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    headers = {"Authorization": f"Bearer {expired_token}"}

    resp = client.get("/api/auth/me", headers=headers)
    assert resp.status_code == 401


def test_jwt_invalid_signature(client):
    payload = {
        "sub": "some_user_id",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "type": "access",
    }
    fake_token = jwt.encode(payload, "wrong-secret-key", algorithm=settings.ALGORITHM)
    headers = {"Authorization": f"Bearer {fake_token}"}

    resp = client.get("/api/auth/me", headers=headers)
    assert resp.status_code == 401


def test_auth_rate_limiting(client):
    settings.RATE_LIMIT_ENABLED = True
    rate_limiter.reset()
    original_limit = settings.AUTH_RATE_LIMIT_PER_MINUTE
    settings.AUTH_RATE_LIMIT_PER_MINUTE = 2
    try:
        r1 = client.post("/api/auth/login", json={"email": "x@peblo.app", "password": "Password123!"})
        r2 = client.post("/api/auth/login", json={"email": "x@peblo.app", "password": "Password123!"})
        r3 = client.post("/api/auth/login", json={"email": "x@peblo.app", "password": "Password123!"})
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 429
    finally:
        settings.AUTH_RATE_LIMIT_PER_MINUTE = original_limit
        settings.RATE_LIMIT_ENABLED = False


def test_bcrypt_verification():
    raw_pass = "MySecretPass_456"
    hashed = get_password_hash(raw_pass)
    assert hashed != raw_pass
    assert verify_password(raw_pass, hashed) is True
    assert verify_password("wrong_password", hashed) is False
