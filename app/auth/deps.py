from typing import Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

from app.auth.local_service import is_local_access_token
from app.core.config import LOCAL_AUTH_JWT_ALGORITHM, LOCAL_AUTH_JWT_ISSUER, LOCAL_AUTH_JWT_SECRET

security = HTTPBearer(auto_error=False)


async def verify_access_token(token: str) -> dict[str, Any]:
    if not is_local_access_token(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer")

    secret = LOCAL_AUTH_JWT_SECRET
    if not secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Auth not configured")

    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[LOCAL_AUTH_JWT_ALGORITHM],
            issuer=LOCAL_AUTH_JWT_ISSUER,
        )
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token invalid or expired: {exc}",
        ) from exc

    if claims.get("token_use") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")

    return claims


async def get_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> str:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    return credentials.credentials


async def verify_token(token: str = Depends(get_bearer_token)) -> dict[str, Any]:
    return await verify_access_token(token)
