"""Account, session, and user-management API."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.auth.principal import ROLES, get_principal
from app.auth.schemas import (
    AuthStatusResponse,
    DeletedResponse,
    LoginRequest,
    MeResponse,
    RevokedResponse,
    SessionResponse,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.auth.service import (
    AuthError,
    accounts_enabled,
    authenticate,
    count_users,
    create_user,
    delete_user,
    get_user,
    list_users,
    revoke_session,
    revoke_user_sessions,
    session_ttl_hours,
    update_user,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _http(exc: AuthError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _actor(request: Request) -> str:
    principal = get_principal(request)
    return principal.username or principal.kind


def _presented_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.headers.get("x-nexus-token", "").strip()


@router.get("/status", response_model=AuthStatusResponse)
async def auth_status() -> dict[str, object]:
    count = count_users()
    return {
        "accounts_enabled": count > 0,
        "user_count": count,
        "roles": list(ROLES),
        "session_ttl_hours": session_ttl_hours(),
    }


@router.post("/login", response_model=SessionResponse)
async def login(payload: LoginRequest) -> dict[str, object]:
    try:
        return authenticate(payload.username, payload.password)
    except AuthError as exc:
        raise _http(exc) from exc


@router.post("/logout", response_model=dict)
async def logout(request: Request) -> dict[str, object]:
    revoked = revoke_session(_presented_token(request))
    return {"revoked": revoked}


@router.get("/me", response_model=MeResponse)
async def me(request: Request) -> dict[str, object]:
    return get_principal(request).as_dict()


@router.get("/users", response_model=list[UserResponse])
async def users_list() -> list[dict[str, object]]:
    return list_users()


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def users_create(payload: UserCreate, request: Request) -> dict[str, object]:
    try:
        return create_user(
            payload.username,
            payload.password,
            payload.role,
            payload.display_name,
            actor=_actor(request),
        )
    except AuthError as exc:
        raise _http(exc) from exc


@router.get("/users/{user_id}", response_model=UserResponse)
async def users_get(user_id: str) -> dict[str, object]:
    try:
        return get_user(user_id)
    except AuthError as exc:
        raise _http(exc) from exc


@router.patch("/users/{user_id}", response_model=UserResponse)
async def users_update(user_id: str, payload: UserUpdate, request: Request) -> dict[str, object]:
    try:
        return update_user(
            user_id,
            display_name=payload.display_name,
            role=payload.role,
            password=payload.password,
            disabled=payload.disabled,
            actor=_actor(request),
        )
    except AuthError as exc:
        raise _http(exc) from exc


@router.delete("/users/{user_id}", response_model=DeletedResponse)
async def users_delete(user_id: str, request: Request) -> dict[str, object]:
    principal = get_principal(request)
    try:
        return delete_user(user_id, actor_user_id=principal.user_id, actor=_actor(request))
    except AuthError as exc:
        raise _http(exc) from exc


@router.post("/users/{user_id}/revoke-sessions", response_model=RevokedResponse)
async def users_revoke_sessions(user_id: str, request: Request) -> dict[str, object]:
    try:
        return {"revoked": revoke_user_sessions(user_id, actor=_actor(request))}
    except AuthError as exc:
        raise _http(exc) from exc
