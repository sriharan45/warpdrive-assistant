"""FastAPI dependencies enforcing JWT authentication and role-based access control (Phase 21)."""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import BackendSettings
from backend.database import get_db_session
from backend.models import User
from backend.security import AuthenticationError, decode_access_token


_bearer_scheme = HTTPBearer(auto_error=False)


def _require_jwt_secret(request: Request) -> str:
    settings: BackendSettings = request.app.state.settings
    if not settings.jwt_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured.",
        )
    return settings.jwt_secret


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: Session = Depends(get_db_session),
) -> User:
    """Validate Bearer JWT signature, expiry, live DB user active state, and token_version."""
    jwt_secret = _require_jwt_secret(request)
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = decode_access_token(credentials.credentials, jwt_secret=jwt_secret)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id = uuid.UUID(str(claims["sub"]))
    user = session.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active or int(user.token_version) != int(claims["ver"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Restrict access strictly to active administrator accounts."""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required.",
        )
    return current_user
