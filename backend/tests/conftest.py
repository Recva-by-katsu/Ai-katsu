"""Pytest fixtures: isolated SQLite DB + TestClient."""
from __future__ import annotations

import os
import sys

os.environ["DATABASE_URL"] = "sqlite:///./test_katsu.db"
os.environ["SECRET_KEY"] = "test-secret-key-32-chars-minimum!!"
os.environ["APP_ENV"] = "test"
# Sandbox endpoints need a token to be "enabled"; the runner itself is patched.
os.environ.setdefault("SANDBOX_TOKEN", "test-sandbox-token")
os.environ["SANDBOX_ENABLED"] = "true"
# Never let CI/host admin bootstrap variables change the fixture account.
os.environ["KATSU_ADMIN_EMAIL"] = ""
os.environ["KATSU_ADMIN_PASSWORD"] = ""

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import User
from app.security import create_access_token, generate_api_key, hash_api_key, hash_password


@pytest.fixture(scope="session", autouse=True)
def _db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def admin_user():
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.email == "admin@example.com").first()
        if not u:
            u = User(email="admin@example.com", password_hash=hash_password("admin-password-123"),
                     role="super_admin", display_name="Test Admin")
            db.add(u)
        # Make the fixture deterministic even if a seeder or another test
        # created the account with different credentials.
        u.password_hash = hash_password("admin-password-123")
        u.role = "super_admin"
        u.is_active = True
        db.commit()
        db.refresh(u)
        return u
    finally:
        db.close()


@pytest.fixture()
def admin_token(admin_user):
    return create_access_token(admin_user.id, admin_user.role)


@pytest.fixture()
def auth_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture()
def api_key_headers(admin_user):
    db = SessionLocal()
    try:
        raw, key_hash, prefix = generate_api_key()
        from app.models import ApiKey
        db.add(ApiKey(user_id=admin_user.id, name="test", key_hash=key_hash, key_prefix=prefix))
        db.commit()
        return {"Authorization": f"Bearer {raw}"}
    finally:
        db.close()
