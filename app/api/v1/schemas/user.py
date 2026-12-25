from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints, field_validator

from app.db.models import UserRole

Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9_-]+$",
    ),
]
# PostgreSQL text columns cannot store NUL characters.
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=30,
        pattern=r"^[^\x00]+$",
    ),
]
Email = Annotated[EmailStr, StringConstraints(max_length=255)]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
CurrentPassword = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class UserRegister(BaseModel):
    email: Email
    username: Username
    first_name: Name
    last_name: Name
    password: Password

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).lower()


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email = None
    username: Username = None
    first_name: Name = None
    last_name: Name = None
    # Required only when the email address changes.
    current_password: CurrentPassword = None

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).lower()


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: CurrentPassword
    new_password: Password


class AccountDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: CurrentPassword


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    username: str
    first_name: str
    last_name: str
    role: UserRole
    is_active: bool
