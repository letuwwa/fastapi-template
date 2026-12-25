from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, status
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.schemas import AuthResponse, TokenPair
from app.api.v1.utils import authenticate_user, create_token_pair
from app.core.security import (
    decode_token,
    get_current_user,
    get_token_user,
    lock_user,
    oauth2_scheme,
)
from app.db.deps import get_db
from app.db.models import TokenBlocklist, User

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginForm:
    def __init__(
        self,
        username: Annotated[
            str, Form(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
        ],
        password: Annotated[str, Form(min_length=8, max_length=128)],
    ) -> None:
        self.username = username
        self.password = password


@router.post("/login", response_model=AuthResponse)
def login_user(
    form_data: LoginForm = Depends(),
    db: Session = Depends(get_db),
) -> dict[str, User | TokenPair]:
    user = authenticate_user(
        db=db,
        username=form_data.username,
        password=form_data.password,
    )
    return {
        "user": user,
        "tokens": create_token_pair(user),
    }


@router.post("/token", response_model=TokenPair)
def token_user(
    form_data: LoginForm = Depends(),
    db: Session = Depends(get_db),
) -> TokenPair:
    user = authenticate_user(
        db=db,
        username=form_data.username,
        password=form_data.password,
    )
    return create_token_pair(user)


@router.post("/refresh", response_model=TokenPair)
def refresh_token(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> TokenPair:
    payload = decode_token(token)
    user = get_token_user(db, payload, token_type="refresh")
    # Build tokens first: the commit expires user, which may then be deleted.
    tokens = create_token_pair(user)
    revoke_session(db, payload, user)
    return tokens


@router.post("/logout")
def logout_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    payload = decode_token(token)
    token_type = payload.get("type")
    if token_type not in {"access", "refresh"}:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_token_user(db, payload, token_type=token_type)
    revoke_session(db, payload, user)

    return {"message": "Session revoked"}


@router.post("/logout-all")
def logout_all_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    lock_user(db, current_user)
    current_user.token_version += 1
    db.commit()
    return {"message": "All sessions revoked"}


def revoke_session(db: Session, payload: dict, user: User) -> None:
    session_id = payload.get("sid")
    session_exp = payload.get("session_exp")
    if not isinstance(session_id, str) or not isinstance(session_exp, (int, float)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    lock_user(db, user)
    now = datetime.now(UTC)
    expires_at = datetime.fromtimestamp(session_exp, tz=UTC)
    db.execute(delete(TokenBlocklist).where(TokenBlocklist.expires_at <= now))
    revoked_token = TokenBlocklist(
        jti=session_id,
        token_type="session",
        user_id=str(user.id),
        expires_at=expires_at,
    )

    db.add(revoked_token)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has already been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
