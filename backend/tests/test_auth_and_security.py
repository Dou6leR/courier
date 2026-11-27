import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth.jwt import create_access_token
from core.auth.password import (
    hash_password,
    hash_password_async,
    verify_password,
    verify_password_async,
)
from core.enums import UserRole
from core.models.admin import Admin
from core.models.client import Client
from core.models.courier import Courier
from core.models.user import User


def test_bcrypt_72_byte_limit() -> None:
    pw = "a" * 72
    hashed = hash_password(pw)
    assert verify_password(pw, hashed) is True
    assert verify_password("a" * 73, hashed) is False

    cyrillic_37 = "б" * 37  # 74 UTF-8 bytes
    with pytest.raises(ValueError, match="72"):
        hash_password(cyrillic_37)
    assert verify_password(cyrillic_37, hashed) is False


async def test_password_async_helpers() -> None:
    hashed = await hash_password_async("SecretPass123")
    assert await verify_password_async("SecretPass123", hashed) is True
    assert await verify_password_async("WrongPass", hashed) is False


async def test_register_rejects_over_72_bytes_and_login_handles_long_password(
    client: AsyncClient,
) -> None:
    res = await client.post(
        "/api/v1/auth/register/client",
        json={
            "full_name": "Тест Юзер",
            "phone": "+380991112233",
            "email": "longpw@example.com",
            "password": "б" * 37,
        },
    )
    assert res.status_code == 422

    ok = await client.post(
        "/api/v1/auth/register/client",
        json={
            "full_name": "Тест Юзер",
            "phone": "+380991112233",
            "email": "ok@example.com",
            "password": "password123",
        },
    )
    assert ok.status_code == 201

    login_long = await client.post(
        "/api/v1/auth/login",
        json={"email": "ok@example.com", "password": "x" * 100},
    )
    assert login_long.status_code == 401


async def test_deactivated_admin_cannot_access_admin_endpoints_and_no_self_deactivate(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    admin_user = User(
        full_name="Admin One",
        phone="+380990000001",
        email="admin@example.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    db_session.add(admin_user)
    await db_session.flush()
    db_session.add(Admin(user_id=admin_user.id))
    await db_session.commit()

    token = create_access_token(admin_user.id, [UserRole.admin])
    headers = {"Authorization": f"Bearer {token}"}

    # Cannot deactivate self
    self_res = await client.patch(
        f"/api/v1/admins/users/{admin_user.id}/status",
        json={"is_active": False},
        headers=headers,
    )
    assert self_res.status_code == 409

    # Once deactivated in DB, existing access token is rejected immediately
    admin_user.is_active = False
    await db_session.commit()

    denied = await client.get("/api/v1/admins/users", headers=headers)
    assert denied.status_code == 403


async def test_check_phone_requires_client_and_hides_inactive_or_non_client(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    c1 = User(
        full_name="Client One",
        phone="+380991111111",
        email="c1@example.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    inactive = User(
        full_name="Inactive Client",
        phone="+380992222222",
        email="c2@example.com",
        password_hash=hash_password("password123"),
        is_active=False,
    )
    courier_only = User(
        full_name="Courier Only",
        phone="+380993333333",
        email="cour@example.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    db_session.add_all([c1, inactive, courier_only])
    await db_session.flush()
    db_session.add_all(
        [
            Client(user_id=c1.id),
            Client(user_id=inactive.id),
            Courier(user_id=courier_only.id),
        ]
    )
    await db_session.commit()

    client_headers = {
        "Authorization": f"Bearer {create_access_token(c1.id, [UserRole.client])}"
    }
    courier_headers = {
        "Authorization": f"Bearer {create_access_token(courier_only.id, [UserRole.courier])}"
    }

    # Courier cannot probe phones
    r_cour = await client.get(
        "/api/v1/users/check-phone",
        params={"phone": "+380991111111"},
        headers=courier_headers,
    )
    assert r_cour.status_code == 403

    # Inactive client and non-client both look like not_found
    r_inact = await client.get(
        "/api/v1/users/check-phone",
        params={"phone": "+380992222222"},
        headers=client_headers,
    )
    assert r_inact.status_code == 200
    assert r_inact.json() == {"exists": False, "reason": "not_found"}

    r_nonclient = await client.get(
        "/api/v1/users/check-phone",
        params={"phone": "+380993333333"},
        headers=client_headers,
    )
    assert r_nonclient.status_code == 200
    assert r_nonclient.json() == {"exists": False, "reason": "not_found"}


async def test_debug_clock_disabled_by_default(client: AsyncClient) -> None:
    res = await client.get("/api/v1/debug/now")
    assert res.status_code == 404
