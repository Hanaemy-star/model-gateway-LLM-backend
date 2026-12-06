from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from dataclasses import asdict

from gateway.auth import require_admin
from gateway.storage.api_keys import APIKeyPrincipal

router = APIRouter(
        prefix="/admin",
        tags=["admin"]
        )

class SetQuotaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_limit: int = Field(
        ge=0,
        strict=True,
    )

class CreateKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=80,
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Name cannot be empty")

        return value


@router.post("/keys", status_code=201)
async def create_api_key(
    payload: CreateKeyRequest,
    request: Request,
    admin: APIKeyPrincipal = Depends(require_admin),
):
    auth = request.app.state.auth_store
    raw_key = await auth.create_key(name=payload.name, is_admin=False)

    principal = await auth.authenticate(raw_key)

    result = {
        "id": principal.id,
        "name": principal.name,
        "api_key": raw_key
    }
    return result

@router.put("/keys/{key_id}/quota")
async def set_key_quota(
    key_id: int,
    payload: SetQuotaRequest,
    request: Request,
    admin: APIKeyPrincipal = Depends(require_admin),
):
    auth = request.app.state.auth_store

    if not await auth.key_exists(key_id):
        raise HTTPException(
            status_code=404,
            detail="Key not exist",
        )

    quota_store = request.app.state.quota_store
    await quota_store.set_limit(key_id, payload.token_limit)

    snapshot = await quota_store.get_snapshot(key_id)

    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail="Snapshot is None",
        )
    result = {
        "key_id": snapshot.key_id,
        "token_limit": snapshot.token_limit,
        "tokens_used": snapshot.tokens_used,
        "tokens_reserved": snapshot.tokens_reserved
    }
    return result


@router.delete(
    "/keys/{key_id}",
    status_code=204,
)
async def deactivate_key(
    key_id: int,
    request: Request,
    admin: APIKeyPrincipal = Depends(require_admin),
):
    auth = request.app.state.auth_store

    if not await auth.key_exists(key_id):
        raise HTTPException(
            status_code=404,
            detail="Key not exist"
            )

    if key_id == admin.id:
        raise HTTPException(
            status_code=409,
            detail="You try deactivate admin's key"
            )
    await auth.deactivate_key(key_id)

@router.get(
    "/keys/{key_id}/quota"
)
async def get_quota(
    key_id: int,
    request: Request,
    admin: APIKeyPrincipal = Depends(require_admin),
):
    auth = request.app.state.auth_store

    if not await auth.key_exists(key_id):
        raise HTTPException(
            status_code=404,
            detail="Key not exist"
            )

    quota_store = request.app.state.quota_store

    snapshot = await quota_store.get_snapshot(key_id)

    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail="Snapshot is None"
            )

    return asdict(snapshot)
