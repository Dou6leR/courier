from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.admins.services.admin_user_service import AdminUserService
from core.auth.dependencies import get_current_user
from core.helpers.db_helper import db_helper
from core.models.user import User
from core.schemas.admin import (
    AdminUserOut,
    AdminUserStatsOut,
    AdminUserStatusIn,
    UserRoleFilter,
)

router = APIRouter()

SessionDep = Annotated[AsyncSession, Depends(db_helper.session_getter)]
CurrentUserDep = Annotated[User, Depends(get_current_user)]


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(
    session: SessionDep,
    role: UserRoleFilter = "all",
    search: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[AdminUserOut]:
    return await AdminUserService.list_users(
        session, role, search, limit=limit, offset=offset
    )


@router.get("/users/stats", response_model=AdminUserStatsOut)
async def get_user_stats(session: SessionDep) -> AdminUserStatsOut:
    return await AdminUserService.stats(session)


@router.patch("/users/{user_id}/status", response_model=AdminUserOut)
async def set_user_status(
    user_id: int,
    data: AdminUserStatusIn,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> AdminUserOut:
    return await AdminUserService.set_active(
        session, user_id, data.is_active, current_user_id=current_user.id
    )
