"""Auth — inscription / connexion opérateurs service client."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps_auth import get_current_user
from app.models import User
from app.schemas import PasswordReset, PasswordResetOut, TokenOut, UserLogin, UserRead, UserRegister
from app.services.auth_security import create_access_token, hash_password, verify_password

router = APIRouter()

DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegister, db: DbSession):
    email = payload.email.strip().lower()
    matricule = payload.matricule.strip().upper()

    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cet email est déjà utilisé.")
    if db.scalar(select(User).where(User.matricule == matricule)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce matricule est déjà utilisé.")

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        matricule=matricule,
        role="operateur",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=TokenOut)
def login(payload: UserLogin, db: DbSession):
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email ou mot de passe incorrect.",
        )
    token = create_access_token(user_id=user.id, email=user.email)
    return TokenOut(access_token=token, token_type="bearer", user=UserRead.model_validate(user))


@router.post("/forgot-password", response_model=PasswordResetOut)
def forgot_password(payload: PasswordReset, db: DbSession):
    email = payload.email.strip().lower()
    matricule = payload.matricule.strip().upper()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or user.matricule != matricule:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email ou matricule incorrect.",
        )
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    return PasswordResetOut(message="Mot de passe mis à jour. Vous pouvez vous connecter.")


@router.get("/me", response_model=UserRead)
def me(current_user: CurrentUser):
    return current_user
