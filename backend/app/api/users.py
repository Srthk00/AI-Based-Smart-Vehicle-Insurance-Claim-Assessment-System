from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from backend.app.db.database import get_db
from backend.app.db.models import User
from backend.app.api.auth import VALID_ROLES, require_roles
from backend.app.core.security import get_password_hash

router = APIRouter(prefix="/users", tags=["Users"])


class UserCreateRequest(BaseModel):
    name: str
    email: str
    password: str = Field(..., min_length=6)
    role: str = "CUSTOMER"
    is_active: bool = True


class UserUpdateRequest(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=6)
    is_active: Optional[bool] = None


class UserRoleUpdateRequest(BaseModel):
    role: str


def _serialize_user(u: User) -> dict:
    return {
        "id": u.user_id,
        "name": u.full_name,
        "email": u.email,
        "role": u.role,
        "is_active": u.is_active,
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "updated_at": u.updated_at.isoformat() if u.updated_at else None,
    }


@router.get("")
@router.get("/")
def list_users(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("ADMIN")),
):
    users = db.query(User).order_by(User.created_at.desc()).all()
    return [_serialize_user(u) for u in users]


@router.get("/{user_id}")
def get_user(
    user_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("ADMIN")),
):
    u = db.query(User).filter_by(user_id=user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    return _serialize_user(u)


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED)
def create_user(
    request: UserCreateRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("ADMIN")),
):
    role = request.role.upper()
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(VALID_ROLES)}")

    email_clean = request.email.strip().lower()
    if db.query(User).filter_by(email=email_clean).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    new_user = User(
        username=email_clean,
        email=email_clean,
        full_name=request.name.strip(),
        hashed_password=get_password_hash(request.password),
        role=role,
        is_active=request.is_active,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return _serialize_user(new_user)


@router.put("/{user_id}")
def update_user(
    user_id: str,
    request: UserUpdateRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("ADMIN")),
):
    u = db.query(User).filter_by(user_id=user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")

    if request.name is not None:
        u.full_name = request.name.strip()
    if request.email is not None:
        email_clean = request.email.strip().lower()
        existing = db.query(User).filter(User.email == email_clean, User.user_id != user_id).first()
        if existing:
            raise HTTPException(status_code=400, detail="Email already in use")
        u.email = email_clean
        u.username = email_clean
    if request.password is not None:
        u.hashed_password = get_password_hash(request.password)
    if request.is_active is not None:
        u.is_active = request.is_active

    db.commit()
    db.refresh(u)
    return _serialize_user(u)


@router.patch("/{user_id}/role")
def update_user_role(
    user_id: str,
    request: UserRoleUpdateRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("ADMIN")),
):
    role = request.role.upper()
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(VALID_ROLES)}")

    u = db.query(User).filter_by(user_id=user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")

    u.role = role
    db.commit()
    db.refresh(u)
    return _serialize_user(u)
