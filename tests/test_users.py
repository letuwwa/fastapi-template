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
        ("first_name", "A\x00b"),
        ("last_name", "A\x00b"),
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
    [
        {"username": "another_user"},
        {"email": "another@example.com"},
        {"email": "another@example.com", "username": "ExampleUser"},
    ],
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


def delete_account(client: TestClient, headers: dict, **changes):
    return client.request(
        "DELETE",
        "/api/v1/users/me",
        headers=headers,
        json={"current_password": REGISTER_PAYLOAD["password"]} | changes,
    )


def login(client: TestClient, password: str = REGISTER_PAYLOAD["password"]):
    return client.post(
        "/api/v1/auth/token",
        data={"username": REGISTER_PAYLOAD["username"], "password": password},
    )


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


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
            "current_password": REGISTER_PAYLOAD["password"],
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
        ("last_name", "x\x00y"),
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
        ("username", "OTHER_USER"),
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
        json={
            field: value,
            "first_name": "Changed",
            "current_password": REGISTER_PAYLOAD["password"],
        },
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


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
@pytest.mark.parametrize(
    "credential", ["missing", "invalid", "refresh", "revoked", "inactive"]
)
def test_profile_changes_require_active_access_token(
    client: TestClient, db: Session, credential: str, method: str
) -> None:
    from sqlalchemy import select

    from app.db.models import User

    body = client.post("/api/v1/users", json=REGISTER_PAYLOAD).json()
    token = body["tokens"][
        "refresh_token" if credential == "refresh" else "access_token"
    ]
    headers = {} if credential == "missing" else {"Authorization": f"Bearer {token}"}
    if credential == "invalid":
        headers = {"Authorization": "Bearer not-a-jwt"}
    if credential == "revoked":
        client.post("/api/v1/auth/logout", headers=headers)
    if credential == "inactive":
        user = db.scalar(select(User))
        user.is_active = False
        db.commit()
    response = client.request(
        method,
        "/api/v1/users/me",
        headers=headers,
        **({"json": {"first_name": "Changed"}} if method == "PATCH" else {}),
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert db.scalar(select(User)).first_name == REGISTER_PAYLOAD["first_name"]


def test_old_routes_are_removed(client: TestClient) -> None:
    for method, path in [
        ("POST", "/auth/register"),
        ("GET", "/auth/me"),
        ("GET", "/auth/admin-only"),
    ]:
        assert client.request(method, f"/api/v1{path}").status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/users" in paths
    assert "/api/v1/users/me/password" in paths
    assert "/api/v1/auth/logout-all" in paths
    assert set(paths["/api/v1/users/me"]) == {"get", "patch", "delete"}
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


def test_account_deletion_removes_account_and_invalidates_all_sessions(
    client: TestClient,
    db: Session,
) -> None:
    from uuid import UUID

    from sqlalchemy import select

    from app.db.models import TokenBlocklist, User

    body = client.post("/api/v1/users", json=REGISTER_PAYLOAD).json()
    original = body["user"]
    first = body["tokens"]
    second = client.post(
        "/api/v1/auth/token",
        data={
            "username": REGISTER_PAYLOAD["username"],
            "password": REGISTER_PAYLOAD["password"],
        },
    ).json()
    third = client.post(
        "/api/v1/auth/token",
        data={
            "username": REGISTER_PAYLOAD["username"],
            "password": REGISTER_PAYLOAD["password"],
        },
    ).json()
    # Keep a revoked session for each account to verify cleanup is scoped.
    client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {first['access_token']}"},
    )
    other, other_headers = authorized_user(
        client, email="other@example.com", username="other_user"
    )
    client.post("/api/v1/auth/logout", headers=other_headers)
    other_tokens = client.post(
        "/api/v1/auth/token",
        data={
            "username": "other_user",
            "password": REGISTER_PAYLOAD["password"],
        },
    ).json()
    assert (
        db.scalar(
            select(TokenBlocklist.id).where(TokenBlocklist.user_id == original["id"])
        )
        is not None
    )

    headers = {"Authorization": f"Bearer {second['access_token']}"}
    response = delete_account(client, headers)
    assert response.status_code == 204
    assert response.content == b""
    assert db.get(User, UUID(original["id"])) is None
    assert (
        db.scalar(
            select(TokenBlocklist.id).where(TokenBlocklist.user_id == original["id"])
        )
        is None
    )
    assert (
        db.scalar(
            select(TokenBlocklist.id).where(TokenBlocklist.user_id == other["id"])
        )
        is not None
    )
    assert (
        client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {other_tokens['access_token']}"},
        ).json()
        == other
    )
    assert delete_account(client, headers).status_code == 401
    for identifier in (original["email"], original["username"]):
        assert (
            client.post(
                "/api/v1/auth/token",
                data={
                    "username": identifier,
                    "password": REGISTER_PAYLOAD["password"],
                },
            ).status_code
            == 401
        )

    replacement = client.post("/api/v1/users", json=REGISTER_PAYLOAD)
    assert replacement.status_code == 201
    assert replacement.json()["user"]["id"] != original["id"]
    # Reusing the identifiers must not revive any deleted account's tokens.
    for tokens in (first, second, third):
        access = {"Authorization": f"Bearer {tokens['access_token']}"}
        refresh = {"Authorization": f"Bearer {tokens['refresh_token']}"}
        assert client.get("/api/v1/users/me", headers=access).status_code == 401
        assert (
            client.patch(
                "/api/v1/users/me", headers=access, json={"first_name": "Changed"}
            ).status_code
            == 401
        )
        assert client.post("/api/v1/auth/refresh", headers=refresh).status_code == 401
        assert client.post("/api/v1/auth/logout", headers=access).status_code == 401


def test_username_case_can_be_changed_by_its_owner(client: TestClient) -> None:
    _, headers = authorized_user(client)
    response = client.patch(
        "/api/v1/users/me", headers=headers, json={"username": "ExampleUser"}
    )
    assert response.status_code == 200
    assert response.json()["username"] == "ExampleUser"


@pytest.mark.parametrize(
    "changes", [{"password": "hunter2"}, {"last_name": None}, {"email": "invalid"}]
)
def test_validation_errors_do_not_echo_input(client: TestClient, changes: dict) -> None:
    payload = {k: v for k, v in (REGISTER_PAYLOAD | changes).items() if v is not None}
    response = client.post("/api/v1/users", json=payload)
    assert response.status_code == 422
    assert payload["password"] not in response.text
    (error,) = response.json()["detail"]
    assert error["loc"] == ["body", *changes]
    assert "input" not in error
    assert error["msg"]


@pytest.mark.parametrize("value", ['"\\ud800"', "NaN", "Infinity"])
@pytest.mark.parametrize("field", ["first_name", "password"])
def test_unencodable_json_values_return_422(
    client: TestClient, field: str, value: str
) -> None:
    import json

    body = json.dumps(REGISTER_PAYLOAD | {field: "REPLACE"}).replace('"REPLACE"', value)
    response = client.post(
        "/api/v1/users", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


def test_unencodable_json_key_returns_422(client: TestClient) -> None:
    _, headers = authorized_user(client)
    response = client.patch(
        "/api/v1/users/me",
        content='{"\\ud800": 1}',
        headers=headers | {"Content-Type": "application/json"},
    )
    assert response.status_code == 422


def assert_session_revoked(client: TestClient, tokens: dict) -> None:
    access = bearer(tokens["access_token"])
    refresh = bearer(tokens["refresh_token"])
    assert client.get("/api/v1/users/me", headers=access).status_code == 401
    assert client.post("/api/v1/auth/refresh", headers=refresh).status_code == 401
    assert client.post("/api/v1/auth/logout", headers=refresh).status_code == 401


def test_password_change_revokes_other_sessions(client: TestClient) -> None:
    first = client.post("/api/v1/users", json=REGISTER_PAYLOAD).json()["tokens"]
    second = login(client).json()
    _, other_headers = authorized_user(
        client, email="other@example.com", username="other_user"
    )
    response = client.post(
        "/api/v1/users/me/password",
        headers=bearer(second["access_token"]),
        json={
            "current_password": REGISTER_PAYLOAD["password"],
            "new_password": "new-password-123",
        },
    )
    assert response.status_code == 200
    for tokens in (first, second):
        assert_session_revoked(client, tokens)
    new = response.json()
    assert (
        client.get("/api/v1/users/me", headers=bearer(new["access_token"])).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/auth/refresh", headers=bearer(new["refresh_token"])
        ).status_code
        == 200
    )
    assert client.get("/api/v1/users/me", headers=other_headers).status_code == 200
    assert login(client).status_code == 401
    assert login(client, "new-password-123").status_code == 200


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"current_password": "wrong"}, 403),
        ({"current_password": None}, 422),
        ({"new_password": "short"}, 422),
        ({"new_password": "x" * 129}, 422),
        ({"role": "admin"}, 422),
    ],
)
def test_rejected_password_change_has_no_effect(
    client: TestClient, changes: dict, expected: int
) -> None:
    _, headers = authorized_user(client)
    payload = {
        "current_password": REGISTER_PAYLOAD["password"],
        "new_password": "new-password-123",
    } | changes
    response = client.post("/api/v1/users/me/password", headers=headers, json=payload)
    assert response.status_code == expected
    assert client.get("/api/v1/users/me", headers=headers).status_code == 200
    assert login(client).status_code == 200


def test_logout_all_revokes_every_session_of_only_that_user(
    client: TestClient,
) -> None:
    first = client.post("/api/v1/users", json=REGISTER_PAYLOAD).json()["tokens"]
    second = login(client).json()
    _, other_headers = authorized_user(
        client, email="other@example.com", username="other_user"
    )
    response = client.post(
        "/api/v1/auth/logout-all", headers=bearer(first["access_token"])
    )
    assert response.status_code == 200
    for tokens in (first, second):
        assert_session_revoked(client, tokens)
    assert client.get("/api/v1/users/me", headers=other_headers).status_code == 200
    assert login(client).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/v1/users/me/password"), ("POST", "/api/v1/auth/logout-all")],
)
def test_session_wide_actions_reject_refresh_and_missing_tokens(
    client: TestClient, method: str, path: str
) -> None:
    tokens = client.post("/api/v1/users", json=REGISTER_PAYLOAD).json()["tokens"]
    for headers in ({}, bearer(tokens["refresh_token"])):
        assert client.request(method, path, headers=headers).status_code == 401


@pytest.mark.parametrize("extra", [{}, {"current_password": "wrong"}])
def test_email_change_requires_current_password(
    client: TestClient, extra: dict
) -> None:
    original, headers = authorized_user(client)
    response = client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={"email": "new@example.com", "first_name": "Changed"} | extra,
    )
    assert response.status_code == 403
    assert client.get("/api/v1/users/me", headers=headers).json() == original


def test_account_deletion_requires_current_password(client: TestClient) -> None:
    original, headers = authorized_user(client)
    assert client.delete("/api/v1/users/me", headers=headers).status_code == 422
    response = delete_account(client, headers, current_password="wrong")
    assert response.status_code == 403
    assert client.get("/api/v1/users/me", headers=headers).json() == original
