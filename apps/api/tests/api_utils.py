from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import AppUser
from app.models.enums import UserRole

ADMIN = "admin@example.com"
VIEWER = "viewer@example.com"


def add_user(
    session: Session, email: str, role: UserRole = UserRole.VIEWER, **fields: object
) -> AppUser:
    user = AppUser(email=email, role=role, **fields)
    session.add(user)
    session.flush()
    return user


def sign_in(api: TestClient, session: Session, role: UserRole = UserRole.ADMIN) -> AppUser:
    """Add a user with `role` and sign the client in as them."""
    user = add_user(session, ADMIN if role == UserRole.ADMIN else VIEWER, role)
    response = api.post("/api/auth/login", json={"email": user.email})
    assert response.status_code == 200, response.text
    return user
