from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.schemas import (
    AccountDeletion,
    AuthResponse,
    PasswordChange,
    TokenPair,
    UserRead,
    UserRegister,
    UserUpdate,
)
from app.api.v1.utils import create_token_pair, verify_current_password
from app.core.security import get_current_user, hash_password, lock_user
from app.db.deps import get_db
from app.db.models import TokenBlocklist, User, UserRole

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_user(
    user_in: UserRegister,
    db: Session = Depends(get_db),
) -> dict[str, User | TokenPair]:
    existing_user = db.scalar(
        select(User).where(
            or_(
                User.email == user_in.email,
                func.lower(User.username) == func.lower(user_in.username),
            )
        )
    )
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or username already exists",
        )

    user = User(
        email=user_in.email,
        username=user_in.username,
        first_name=user_in.first_name,
        last_name=user_in.last_name,
        hashed_password=hash_password(user_in.password),
        role=UserRole.REGULAR,
    )

    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or username already exists",
        ) from exc

    db.refresh(user)
    return {
        "user": user,
        "tokens": create_token_pair(user),
    }


@router.get("/me", response_model=UserRead)
def read_current_user(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.patch("/me", response_model=UserRead)
def update_current_user(
    user_in: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserRead:
    changes = user_in.model_dump(exclude_unset=True, exclude={"current_password"})
    if changes.get("email", current_user.email) != current_user.email:
        verify_current_password(current_user, user_in.current_password)

    lock_user(db, current_user)
    identifiers = []
    if "email" in changes:
        identifiers.append(User.email == changes["email"])
    if "username" in changes:
        identifiers.append(func.lower(User.username) == func.lower(changes["username"]))
    if (
        identifiers
        and db.scalar(
            select(User.id).where(User.id != current_user.id, or_(*identifiers))
        )
        is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or username already exists",
        )

    for field, value in changes.items():
        setattr(current_user, field, value)
    # Read before committing: the account may be deleted once the lock is released.
    updated_user = UserRead.model_validate(current_user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or username already exists",
        ) from exc
    return updated_user


@router.post("/me/password", response_model=TokenPair)
def change_password(
    password_in: PasswordChange,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TokenPair:
    verify_current_password(current_user, password_in.current_password)
    hashed_password = hash_password(password_in.new_password)

    # A concurrent password change bumps the version, so this lock rejects us.
    lock_user(db, current_user)
    current_user.hashed_password = hashed_password
    current_user.token_version += 1
    tokens = create_token_pair(current_user)
    db.commit()
    return tokens


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_current_user(
    deletion_in: AccountDeletion,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    verify_current_password(current_user, deletion_in.current_password)
    lock_user(db, current_user)
    db.execute(
        delete(TokenBlocklist).where(TokenBlocklist.user_id == str(current_user.id))
    )
    db.delete(current_user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
