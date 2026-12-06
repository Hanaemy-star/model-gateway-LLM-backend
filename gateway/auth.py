
from fastapi import Depends, HTTPException, Request
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)

from gateway.storage.api_keys import APIKeyPrincipal

security = HTTPBearer(auto_error=False)

async def require_api_key(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(security)
) -> APIKeyPrincipal:
    if credentials is None or credentials.credentials is None:
        raise HTTPException(
                 status_code=401,
                 detail="Invalid or missing API key",
                 headers={"WWW-Authenticate": "Bearer"},
        )

    raw_key = credentials.credentials

    auth = await request.app.state.auth_store.authenticate(raw_key)

    if auth is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return auth

async def require_admin(
    principal: APIKeyPrincipal = Depends(require_api_key),
) -> APIKeyPrincipal:

    if not principal.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Admin access required",
        )

    return principal
