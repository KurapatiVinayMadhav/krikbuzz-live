"""Authentication and role integration tests against the real FastAPI server."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models import User
from conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bearer, signup

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_health_returns_exact_contract(client):
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_signup_returns_token_and_fan_user(client):
    response = await client.post(
        "/api/auth/signup",
        json={"email": "Fan@Example.com", "password": "securepassword", "name": "  Fan   Name  "},
    )
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data["token"], str) and len(data["token"]) > 20
    assert data["user"]["email"] == "fan@example.com"
    assert data["user"]["name"] == "Fan Name"
    assert data["user"]["role"] == "fan"
    assert "id" in data["user"]
    assert "password" not in data
    assert "password_hash" not in data["user"]


async def test_signup_ignores_client_supplied_admin_role(client):
    response = await client.post(
        "/api/auth/signup",
        json={"email": "sneaky@example.com", "password": "securepassword", "name": "Sneaky Fan", "role": "admin"},
    )
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "fan"


async def test_signup_stores_bcrypt_hash_not_plaintext(client):
    await signup(client, "hashcheck@example.com", "Hash Check", "PlaintextSecret1!")
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == "hashcheck@example.com"))
    assert user is not None
    assert user.password_hash != "PlaintextSecret1!"
    assert user.password_hash.startswith("$2")
    assert "PlaintextSecret1!" not in user.password_hash


async def test_duplicate_signup_returns_409_case_insensitive(client):
    await signup(client, "dupe@example.com", "First Fan")
    response = await client.post(
        "/api/auth/signup",
        json={"email": "DUPE@example.com", "password": "anotherpassword", "name": "Second Fan"},
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": "securepassword", "name": "Fan Name"},
        {"email": "short@example.com", "password": "short", "name": "Fan Name"},
        {"email": "shortname@example.com", "password": "securepassword", "name": "A"},
        {"email": "blank@example.com", "password": "securepassword", "name": "   "},
        {"email": "missing@example.com", "name": "Fan Name"},
    ],
)
async def test_signup_validation_errors(client, payload):
    response = await client.post("/api/auth/signup", json=payload)
    assert response.status_code == 422


async def test_login_success_and_failure(client):
    signup_data = await signup(client, "login@example.com", "Login Fan", "MySecret123!")
    ok = await client.post("/api/auth/login", json={"email": "LOGIN@example.com", "password": "MySecret123!"})
    assert ok.status_code == 200
    assert ok.json()["user"]["id"] == signup_data["user"]["id"]
    assert ok.json()["token"]

    wrong = await client.post("/api/auth/login", json={"email": "login@example.com", "password": "wrongpassword"})
    assert wrong.status_code == 401
    unknown = await client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever123"})
    assert unknown.status_code == 401
    assert "password" not in wrong.text.lower() or "Invalid email or password" in wrong.text


async def test_me_requires_valid_bearer_token(client):
    data = await signup(client, "me@example.com", "Me Fan")
    token = data["token"]
    ok = await client.get("/api/auth/me", headers=bearer(token))
    assert ok.status_code == 200
    assert ok.json() == data["user"]

    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/auth/me", headers=bearer("not-a-jwt"))).status_code == 401

    settings = get_settings()
    expired = jwt.encode(
        {"sub": data["user"]["id"], "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    assert (await client.get("/api/auth/me", headers=bearer(expired))).status_code == 401

    wrong_secret = jwt.encode(
        {"sub": data["user"]["id"], "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        "a-different-secret-that-is-long-enough-1234567890",
        algorithm="HS256",
    )
    assert (await client.get("/api/auth/me", headers=bearer(wrong_secret))).status_code == 401


async def test_token_for_deleted_user_is_rejected(client):
    data = await signup(client, "deleted@example.com", "Deleted Fan")
    async with AsyncSessionLocal() as db:
        user = await db.get(User, data["user"]["id"])
        await db.delete(user)
        await db.commit()
    assert (await client.get("/api/auth/me", headers=bearer(data["token"]))).status_code == 401


async def test_seeded_admin_can_login_and_has_admin_role(client):
    response = await client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"
