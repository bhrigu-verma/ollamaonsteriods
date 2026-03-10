"""
Authentication — JWT-based auth for the Atlas API.

Supports:
  - JWT bearer token validation
  - User identity extraction
  - Integration with SSO (via JWT claims)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from src.core.config import get_settings
from src.core.exceptions import AuthenticationError
from src.core.logging import get_logger
from src.core.models import Permission

logger = get_logger(__name__)

security_scheme = HTTPBearer(auto_error=False)


# ── User model ───────────────────────────────────────────────────────────────


class User(BaseModel):
    """Authenticated user extracted from JWT claims."""

    user_id: str
    email: str
    name: str = ""
    tenant_id: str = "default"
    roles: list[str] = Field(default_factory=list)
    permissions: list[Permission] = Field(default_factory=list)
    github_username: str | None = None
    slack_user_id: str | None = None
    jira_account_id: str | None = None


# ── Token operations ─────────────────────────────────────────────────────────


def create_access_token(
    user_id: str,
    email: str,
    tenant_id: str = "default",
    name: str = "",
    roles: list[str] | None = None,
    github_username: str | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """
    Create a signed JWT access token.

    Used primarily for development and service-to-service auth.
    In production, tokens come from the SSO/IdP.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)

    if expires_delta is None:
        expires_delta = timedelta(minutes=settings.jwt_expire_minutes)

    payload = {
        "sub": user_id,
        "email": email,
        "name": name,
        "tenant_id": tenant_id,
        "roles": roles or [],
        "github_username": github_username,
        "iat": now,
        "exp": now + expires_delta,
        "iss": "atlas",
    }

    return jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def decode_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT token."""
    settings = get_settings()

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            issuer="atlas",
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Token has expired")
    except jwt.InvalidTokenError as e:
        raise AuthenticationError(f"Invalid token: {e}")


# ── FastAPI dependency ───────────────────────────────────────────────────────


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security_scheme),
) -> User:
    """
    FastAPI dependency that extracts the authenticated user from the JWT.

    In development mode (ATLAS_ENVIRONMENT=development), allows unauthenticated
    access with a default dev user.
    """
    settings = get_settings()

    # Development bypass — no auth required
    if settings.environment == "development" and credentials is None:
        logger.debug("atlas.auth.dev_bypass", msg="Using default dev user")
        return User(
            user_id="dev-user",
            email="dev@atlas.local",
            name="Dev User",
            tenant_id="default",
            roles=["admin"],
            permissions=[],
        )

    if credentials is None:
        raise AuthenticationError("Missing authorization header")

    payload = decode_token(credentials.credentials)

    return User(
        user_id=payload["sub"],
        email=payload.get("email", ""),
        name=payload.get("name", ""),
        tenant_id=payload.get("tenant_id", "default"),
        roles=payload.get("roles", []),
        permissions=[],  # Resolved by permission resolver
        github_username=payload.get("github_username"),
    )


async def require_role(role: str):
    """Factory for FastAPI dependency that requires a specific role."""

    async def checker(user: User = Depends(get_current_user)) -> User:
        if role not in user.roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{role}' required",
            )
        return user

    return checker
