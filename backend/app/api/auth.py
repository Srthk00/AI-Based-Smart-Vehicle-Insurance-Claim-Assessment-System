from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from backend.app.db.database import get_db
from backend.app.db.models import User, TokenBlacklist
from backend.app.core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    decode_access_token,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])

VALID_ROLES = ("ADMIN", "CUSTOMER", "MIDDLE_MAN", "SURVEYER")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


class LoginRequest(BaseModel):
    email: Optional[str] = None
    username: Optional[str] = None
    password: str


class RegisterRequest(BaseModel):
    name: Optional[str] = None
    full_name: Optional[str] = None
    email: str
    password: str = Field(..., min_length=6)


class UserSummary(BaseModel):
    id: str
    name: str
    email: str
    role: str
    is_active: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserSummary
    username: str
    role: str
    full_name: str


def _to_user_summary(user: User) -> UserSummary:
    return UserSummary(
        id=user.user_id,
        name=user.full_name,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
    )


def get_current_user(
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Optional[User]:
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    jti = payload.get("jti")
    if jti and db.query(TokenBlacklist).filter_by(jti=jti).first():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been invalidated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = (
        db.query(User).filter_by(user_id=sub).first()
        or db.query(User).filter_by(email=sub).first()
        or db.query(User).filter_by(username=sub).first()
    )
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive")
    return user


def require_user(current_user: Optional[User] = Depends(get_current_user)) -> User:
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return current_user


def require_roles(*allowed_roles: str):
    """Reusable RBAC dependency enforcing that current_user has one of allowed_roles."""
    allowed = {r.upper() for r in allowed_roles}

    def _role_checker(current_user: User = Depends(require_user)) -> User:
        if current_user.role.upper() not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. Required role: {', '.join(sorted(allowed))}",
            )
        return current_user

    return _role_checker


@router.post("/login", response_model=TokenResponse)
def login(request: LoginRequest, db: Session = Depends(get_db)):
    identifier = (request.email or request.username or "").strip().lower()
    if not identifier:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email is required")

    user = (
        db.query(User).filter(User.email == identifier).first()
        or db.query(User).filter(User.username == identifier).first()
    )
    if not user or not verify_password(request.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive")

    token = create_access_token(subject=user.user_id, role=user.role, email=user.email)
    return TokenResponse(
        access_token=token,
        user=_to_user_summary(user),
        username=user.username or user.email,
        role=user.role,
        full_name=user.full_name,
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(request: RegisterRequest, db: Session = Depends(get_db)):
    email_clean = request.email.strip().lower()
    display_name = (request.name or request.full_name or "").strip()
    if not display_name:
        raise HTTPException(status_code=400, detail="Name is required")

    if db.query(User).filter_by(email=email_clean).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    hashed = get_password_hash(request.password)
    # Always assign CUSTOMER on public registration to prevent privilege escalation
    new_user = User(
        username=email_clean,
        email=email_clean,
        hashed_password=hashed,
        role="CUSTOMER",
        full_name=display_name,
        is_active=True,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    token = create_access_token(subject=new_user.user_id, role=new_user.role, email=new_user.email)
    return TokenResponse(
        access_token=token,
        user=_to_user_summary(new_user),
        username=new_user.username or new_user.email,
        role=new_user.role,
        full_name=new_user.full_name,
    )


@router.post("/logout")
def logout(
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    if token:
        payload = decode_access_token(token)
        if payload and payload.get("jti"):
            jti = payload["jti"]
            exp_ts = payload.get("exp")
            expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc) if exp_ts else None
            if not db.query(TokenBlacklist).filter_by(jti=jti).first():
                db.add(TokenBlacklist(jti=jti, expires_at=expires_at))
                db.commit()
    return {"status": "success", "message": "Logged out successfully"}


@router.get("/me")
def me(current_user: User = Depends(require_user)):
    return {
        "authenticated": True,
        "id": current_user.user_id,
        "name": current_user.full_name,
        "email": current_user.email,
        "role": current_user.role,
        "is_active": current_user.is_active,
    }
