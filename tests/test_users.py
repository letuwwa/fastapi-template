import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.v1.schemas import UserRegister
from app.api.v1.users import register_user
from tests.helpers import REGISTER_PAYLOAD, register


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "not-an-email"),
        ("email", ""),
        ("username", "   "),
        ("username", "user@example.com"),
        ("username", "invalid username"),
        ("first_name", ""),
        ("last_name", "   "),
    ],
)
def test_registration_rejects_invalid_identity_fields(
    field: str,
    value: str,
) -> None:
    payload = REGISTER_PAYLOAD | {field: value}

    with pytest.raises(ValidationError):
        UserRegister.model_validate(payload)


def test_registration_normalizes_email_and_names(db: Session) -> None:
    payload = REGISTER_PAYLOAD | {
        "email": " User@EXAMPLE.com ",
        "username": " exampleuser ",
        "first_name": " Example ",
        "last_name": " User ",
    }

    user_in = UserRegister.model_validate(payload)
    response = register_user(user_in, db)

    user = response["user"]
    assert user.email == "user@example.com"
    assert user.username == "exampleuser"
    assert user.first_name == "Example"
    assert user.last_name == "User"


@pytest.mark.parametrize(
    "changes",
    [{"username": "another_user"}, {"email": "another@example.com"}],
)
def test_registration_rejects_each_duplicate_identifier(
    client: TestClient, changes: dict
) -> None:
    assert client.post("/api/v1/users", json=REGISTER_PAYLOAD).status_code == 201
    response = client.post("/api/v1/users", json=REGISTER_PAYLOAD | changes)
    assert response.status_code == 409
    assert response.json()["detail"] == "Email or username already exists"


def authorized_user(client: TestClient, **changes) -> tuple[dict, dict]:
    response = client.post("/api/v1/users", json=REGISTER_PAYLOAD | changes)
    assert response.status_code == 201
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['tokens']['access_token']}"}


def test_profile_update_is_partial_normalized_and_persistent(
    client: TestClient,
) -> None:
    original, headers = authorized_user(client)
    response = client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={
            "email": " New@EXAMPLE.com ",
            "username": " new_user ",
            "first_name": " New ",
            "last_name": " Name ",
        },
    )
    assert response.status_code == 200
    expected = original | {
        "email": "new@example.com",
        "username": "new_user",
        "first_name": "New",
        "last_name": "Name",
    }
    assert response.json() == expected
    assert client.get("/api/v1/users/me", headers=headers).json() == expected
    assert client.patch(
        "/api/v1/users/me", headers=headers, json={"first_name": "Only"}
    ).json() == expected | {"first_name": "Only"}
    for identifier in ("new_user", "NEW@EXAMPLE.COM"):
        assert (
            client.post(
                "/api/v1/auth/token",
                data={"username": identifier, "password": REGISTER_PAYLOAD["password"]},
            ).status_code
            == 200
        )
    assert (
        client.post(
            "/api/v1/auth/token",
            data={
                "username": original["username"],
                "password": REGISTER_PAYLOAD["password"],
            },
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("email", "invalid"),
        ("username", "user@example.com"),
        ("username", "x" * 101),
        ("first_name", " "),
        ("last_name", "x" * 31),
        *[(field, None) for field in ("email", "username", "first_name", "last_name")],
        ("role", "admin"),
        ("is_active", False),
        ("password", "newpassword123"),
        ("hashed_password", "hash"),
        ("id", "another-user"),
    ],
)
def test_profile_update_rejects_invalid_or_protected_fields(
    client: TestClient,
    field: str,
    value: object,
) -> None:
    original, headers = authorized_user(client)
    response = client.patch("/api/v1/users/me", headers=headers, json={field: value})
    assert response.status_code == 422
    assert client.get("/api/v1/users/me", headers=headers).json() == original


@pytest.mark.parametrize(
    "field,value",
    [
        ("email", " OTHER@EXAMPLE.COM "),
        ("username", "other_user"),
    ],
)
def test_profile_update_duplicate_is_atomic(
    client: TestClient, field: str, value: str
) -> None:
    original, headers = authorized_user(client)
    other, other_headers = authorized_user(
        client, email="other@example.com", username="other_user"
    )
    response = client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={field: value, "first_name": "Changed"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Email or username already exists"
    assert client.get("/api/v1/users/me", headers=headers).json() == original
    assert client.get("/api/v1/users/me", headers=other_headers).json() == other


def test_profile_update_accepts_unchanged_and_empty_payloads(
    client: TestClient,
) -> None:
    original, headers = authorized_user(client)
    for payload in ({}, {"email": original["email"], "username": original["username"]}):
        response = client.patch("/api/v1/users/me", headers=headers, json=payload)
        assert response.status_code == 200
        assert response.json() == original


@pytest.mark.parametrize("credential", ["missing", "refresh", "revoked", "inactive"])
def test_profile_update_requires_active_access_token(
    client: TestClient, db: Session, credential: str
) -> None:
    from sqlalchemy import select

    from app.db.models import User

    body = client.post("/api/v1/users", json=REGISTER_PAYLOAD).json()
    token = body["tokens"][
        "refresh_token" if credential == "refresh" else "access_token"
    ]
    headers = {} if credential == "missing" else {"Authorization": f"Bearer {token}"}
    if credential == "revoked":
        client.post("/api/v1/auth/logout", headers=headers)
    if credential == "inactive":
        user = db.scalar(select(User))
        user.is_active = False
        db.commit()
    response = client.patch(
        "/api/v1/users/me", headers=headers, json={"first_name": "Changed"}
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_old_routes_are_removed(client: TestClient) -> None:
    for method, path in [
        ("POST", "/auth/register"),
        ("GET", "/auth/me"),
        ("GET", "/auth/admin-only"),
    ]:
        assert client.request(method, f"/api/v1{path}").status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/users" in paths
    assert set(paths["/api/v1/users/me"]) == {"get", "patch"}
    assert not any(
        path in paths
        for path in (
            "/api/v1/auth/register",
            "/api/v1/auth/me",
            "/api/v1/auth/admin-only",
        )
    )


def test_update_uniqueness_race_rolls_back(db: Session, monkeypatch) -> None:
    from fastapi import HTTPException
    from sqlalchemy.exc import IntegrityError

    from app.api.v1.schemas import UserUpdate
    from app.api.v1.users import update_current_user

    user = register(db)["user"]
    original_name = user.first_name

    def fail_commit():
        db.flush()
        raise IntegrityError("update", {}, Exception("duplicate identifier"))

    monkeypatch.setattr(db, "commit", fail_commit)
    with pytest.raises(HTTPException) as error:
        update_current_user(UserUpdate(first_name="Changed"), user, db)
    assert error.value.status_code == 409
    db.refresh(user)
    assert user.first_name == original_name
