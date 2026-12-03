from sqlalchemy.orm import Session

from app.api.v1.schemas import UserRegister
from app.api.v1.users import register_user

REGISTER_PAYLOAD = {
    "email": "User@Example.com",
    "username": "exampleuser",
    "first_name": "Example",
    "last_name": "User",
    "password": "password123456",
}


def register(db: Session) -> dict:
    return register_user(UserRegister.model_validate(REGISTER_PAYLOAD), db)
