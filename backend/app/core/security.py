"""Demo personas, roles and bearer tokens.

Roles decide what a person may do; separation-of-duties rules (who may approve what) live in
``app.workflow.service`` because they depend on the invoice's history, not just the role.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.core.config import Settings, get_settings

Role = Literal["ap_clerk", "ap_manager", "controller", "cfo", "buyer", "admin"]


class User(BaseModel):
    username: str
    display_name: str
    title: str
    roles: list[Role]

    def has(self, *roles: str) -> bool:
        return any(r in self.roles for r in roles)


PERSONAS: dict[str, User] = {
    "jellis": User(username="jellis", display_name="Jordan Ellis", title="AP specialist", roles=["ap_clerk"]),
    "mdiaz": User(username="mdiaz", display_name="Morgan Diaz", title="AP manager", roles=["ap_clerk", "ap_manager"]),
    "achen": User(username="achen", display_name="Avery Chen", title="Controller", roles=["controller"]),
    "hquinn": User(username="hquinn", display_name="Harper Quinn", title="Chief financial officer", roles=["cfo"]),
    "rkhan": User(username="rkhan", display_name="Rina Khan", title="Buyer, procurement", roles=["buyer"]),
    "sokoro": User(username="sokoro", display_name="Sam Okoro", title="Finance systems admin", roles=["admin"]),
}

_bearer = HTTPBearer(auto_error=False)
ALGORITHM = "HS256"
ISSUER = "agentic-procure-to-pay"


def issue_token(user: User, settings: Settings) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": user.username,
        "name": user.display_name,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_ttl_minutes)).timestamp()),
        "iss": ISSUER,
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_token(token: str, settings: Settings) -> User:
    try:
        claims = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=[ALGORITHM], issuer=ISSUER)
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc
    persona = PERSONAS.get(str(claims.get("sub")))
    if persona is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown principal")
    return persona  # roles come from the directory (here: PERSONAS), never from the token


async def current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    if creds is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Missing bearer token", headers={"WWW-Authenticate": "Bearer"}
        )
    return decode_token(creds.credentials, settings)


CurrentUser = Annotated[User, Depends(current_user)]


def require(user: User, *roles: str) -> None:
    if not user.has(*roles):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires one of: {', '.join(roles)}")
