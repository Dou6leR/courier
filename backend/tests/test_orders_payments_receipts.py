from datetime import datetime, timedelta, timezone

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.orders.services.order_service import SERVICE_FEE
from core.auth.jwt import create_access_token
from core.auth.password import hash_password
from core.enums import UserRole
from core.models.address import Address
from core.models.admin import Admin
from core.models.cargo import Cargo
from core.models.client import Client
from core.models.courier import Courier
from core.models.courier_route_stop import CourierRouteStop
from core.models.enums import OrderStatus, PaymentMethod, RouteStopType, TransportType
from core.models.order import Order
from core.models.order_logistics import OrderLogistics
from core.models.payment import Payment
from core.models.transport import Transport
from core.models.user import User


async def _seed_client(
    db: AsyncSession, full_name: str, phone: str, email: str
) -> User:
    u = User(
        full_name=full_name,
        phone=phone,
        email=email,
        password_hash=hash_password("password123"),
        is_active=True,
    )
    db.add(u)
    await db.flush()
    db.add(Client(user_id=u.id))
    return u


async def test_receipt_precision_and_courier_payout_option2(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    sender = await _seed_client(db_session, "Sender", "+380991000001", "s@ex.com")
    await _seed_client(db_session, "Recip", "+380991000002", "r@ex.com")
    cour_user = User(
        full_name="Courier",
        phone="+380991000003",
        email="cour@ex.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    db_session.add(cour_user)
    await db_session.flush()
    db_session.add(Courier(user_id=cour_user.id))
    await db_session.commit()

    sender_headers = {
        "Authorization": f"Bearer {create_access_token(sender.id, [UserRole.client])}"
    }
    cour_headers = {
        "Authorization": f"Bearer {create_access_token(cour_user.id, [UserRole.courier])}"
    }

    pickup_at = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    create_res = await client.post(
        "/api/v1/orders/",
        headers=sender_headers,
        json={
            "my_role": "sender",
            "counterparty_phone": "+380991000002",
            "weight": 5.0,
            "volume": 0.004,
            "requested_pickup_from": pickup_at,
            "pickup_address": {
                "city": "Львів",
                "street": "вул. Шевченка",
                "building": "10",
                "lat": 49.84,
                "lon": 24.02,
            },
            "delivery_address": {
                "city": "Львів",
                "street": "просп. Свободи",
                "building": "1",
                "lat": 49.842,
                "lon": 24.026,
            },
            "payment_method": "card",
        },
    )
    assert create_res.status_code == 201, create_res.text
    order_data = create_res.json()
    order_id = order_data["id"]

    # Volume 0.004 must NOT be truncated to 0.00
    assert order_data["volume"] == 0.004
    # 100 + 5*2 + 0.004*500 + 50 = 162.0
    assert order_data["payment"]["amount"] == 162.0

    # Assign courier directly for receipt check
    logistics = await db_session.get(OrderLogistics, order_id)
    assert logistics is not None
    logistics.courier_id = cour_user.id
    await db_session.commit()

    # Client receipt
    c_rec = await client.get(f"/api/v1/orders/{order_id}/receipt", headers=sender_headers)
    assert c_rec.status_code == 200
    c_body = c_rec.json()
    assert c_body["total"] == 162.0
    assert round(sum(i["amount"] for i in c_body["items"]), 2) == c_body["total"]

    # Courier payout receipt (Option 2: +SERVICE_FEE and -SERVICE_FEE)
    k_rec = await client.get(
        f"/api/v1/couriers/orders/{order_id}/receipt", headers=cour_headers
    )
    assert k_rec.status_code == 200
    k_body = k_rec.json()
    assert k_body["total"] == 162.0 - SERVICE_FEE
    assert round(sum(i["amount"] for i in k_body["items"]), 2) == k_body["total"]
    amounts = [i["amount"] for i in k_body["items"]]
    assert SERVICE_FEE in amounts
    assert -SERVICE_FEE in amounts


async def test_cancelled_order_guards_and_admin_cancel_clears_route(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    sender = await _seed_client(db_session, "S", "+380991000011", "s2@ex.com")
    recipient = await _seed_client(db_session, "R", "+380991000012", "r2@ex.com")
    admin_u = User(
        full_name="Admin",
        phone="+380991000013",
        email="adm2@ex.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    cour_u = User(
        full_name="Courier",
        phone="+380991000014",
        email="cour2@ex.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    transport = Transport(
        model="Bike", type=TransportType.BIKE, max_weight=20.0, max_volume=0.2
    )
    db_session.add_all([admin_u, cour_u, transport])
    await db_session.flush()
    db_session.add(Admin(user_id=admin_u.id))
    db_session.add(
        Courier(
            user_id=cour_u.id,
            transport_id=transport.id,
            last_known_lat=49.84,
            last_known_lon=24.02,
        )
    )
    p_addr = Address(city="Львів", street="А", building="1", lat=49.841, lon=24.021)
    d_addr = Address(city="Львів", street="Б", building="2", lat=49.845, lon=24.03)
    db_session.add_all([p_addr, d_addr])
    await db_session.flush()

    now = datetime.now(timezone.utc)
    order = Order(
        status=OrderStatus.ASSIGNED,
        is_confirmed=False,
        created_by_user_id=sender.id,
        sender_id=sender.id,
        recipient_id=recipient.id,
    )
    db_session.add(order)
    await db_session.flush()
    db_session.add(Cargo(order_id=order.id, weight=2.0, volume=0.01))
    db_session.add(
        OrderLogistics(
            order_id=order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=d_addr.id,
            courier_id=cour_u.id,
            requested_pickup_from=now + timedelta(hours=1),
            requested_pickup_to=now + timedelta(hours=3),
        )
    )
    db_session.add(
        Payment(
            order_id=order.id,
            amount=159.0,
            payment_method=PaymentMethod.CARD,
            paid_at=None,
        )
    )
    db_session.add(
        CourierRouteStop(
            courier_id=cour_u.id,
            plan_date=now.date(),
            seq=0,
            order_id=order.id,
            stop_type=RouteStopType.PICKUP,
            estimated_arrival_time=now + timedelta(hours=1),
        )
    )
    await db_session.commit()
    order_id = order.id

    admin_headers = {
        "Authorization": f"Bearer {create_access_token(admin_u.id, [UserRole.admin])}"
    }
    sender_headers = {
        "Authorization": f"Bearer {create_access_token(sender.id, [UserRole.client])}"
    }
    recip_headers = {
        "Authorization": f"Bearer {create_access_token(recipient.id, [UserRole.client])}"
    }

    # Cannot refund non-cancelled unpaid order
    ref_bad = await client.post(
        f"/api/v1/admins/orders/{order_id}/refund", headers=admin_headers
    )
    assert ref_bad.status_code == 409

    # Admin cancels assigned order -> clears courier_id and route stops
    cancel_res = await client.post(
        f"/api/v1/admins/orders/{order_id}/cancel", headers=admin_headers
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    db_session.expire_all()
    log = await db_session.get(OrderLogistics, order_id)
    assert log is not None and log.courier_id is None
    stops = (
        await db_session.scalars(
            select(CourierRouteStop).where(CourierRouteStop.order_id == order_id)
        )
    ).all()
    assert stops == []

    # Cancelled order cannot be confirmed or paid
    conf_res = await client.post(
        f"/api/v1/orders/{order_id}/confirm", headers=recip_headers
    )
    assert conf_res.status_code == 409

    pay_res = await client.post(
        f"/api/v1/orders/{order_id}/pay", headers=sender_headers
    )
    assert pay_res.status_code == 409


async def test_courier_stats_aggregates_all_delivered_orders_over_30_days(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    sender = await _seed_client(db_session, "S3", "+380991000021", "s3@ex.com")
    recipient = await _seed_client(db_session, "R3", "+380991000022", "r3@ex.com")
    cour_u = User(
        full_name="Courier3",
        phone="+380991000023",
        email="cour3@ex.com",
        password_hash=hash_password("password123"),
        is_active=True,
    )
    db_session.add(cour_u)
    await db_session.flush()
    db_session.add(Courier(user_id=cour_u.id))
    p_addr = Address(city="Львів", street="П", building="1", lat=49.84, lon=24.02)
    d_addr = Address(city="Львів", street="Д", building="2", lat=49.85, lon=24.03)
    db_session.add_all([p_addr, d_addr])
    await db_session.flush()

    now = datetime.now(timezone.utc)
    # Seed 22 delivered orders within last 30 days (> page limit 20):
    # 12 paid (payout 150 each = 1800) + 10 unpaid (payout 100 each = 1000) => 2800 total
    for idx in range(22):
        o = Order(
            status=OrderStatus.DELIVERED,
            is_confirmed=True,
            created_by_user_id=sender.id,
            sender_id=sender.id,
            recipient_id=recipient.id,
            created_at=now - timedelta(days=idx % 20),
        )
        db_session.add(o)
        await db_session.flush()
        db_session.add(Cargo(order_id=o.id, weight=5.0, volume=0.01))
        db_session.add(
            OrderLogistics(
                order_id=o.id,
                pickup_address_id=p_addr.id,
                delivery_address_id=d_addr.id,
                courier_id=cour_u.id,
                requested_pickup_from=now - timedelta(days=idx % 20),
                requested_pickup_to=now - timedelta(days=idx % 20) + timedelta(hours=2),
            )
        )
        is_paid = idx < 12
        amount = 150.0 + SERVICE_FEE if is_paid else 100.0 + SERVICE_FEE
        db_session.add(
            Payment(
                order_id=o.id,
                amount=amount,
                payment_method=PaymentMethod.CARD,
                paid_at=now if is_paid else None,
            )
        )

    # Seed 1 delivered order older than 30 days (excluded from last_month, included in all)
    old_order = Order(
        status=OrderStatus.DELIVERED,
        is_confirmed=True,
        created_by_user_id=sender.id,
        sender_id=sender.id,
        recipient_id=recipient.id,
        created_at=now - timedelta(days=35),
    )
    db_session.add(old_order)
    await db_session.flush()
    db_session.add(Cargo(order_id=old_order.id, weight=5.0, volume=0.01))
    db_session.add(
        OrderLogistics(
            order_id=old_order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=d_addr.id,
            courier_id=cour_u.id,
            requested_pickup_from=now - timedelta(days=35),
            requested_pickup_to=now - timedelta(days=35) + timedelta(hours=2),
        )
    )
    db_session.add(
        Payment(
            order_id=old_order.id,
            amount=300.0 + SERVICE_FEE,
            payment_method=PaymentMethod.CARD,
            paid_at=now - timedelta(days=35),
        )
    )

    # Seed 1 ASSIGNED order within 30 days (excluded from delivered earnings)
    assigned_order = Order(
        status=OrderStatus.ASSIGNED,
        is_confirmed=True,
        created_by_user_id=sender.id,
        sender_id=sender.id,
        recipient_id=recipient.id,
        created_at=now - timedelta(days=1),
    )
    db_session.add(assigned_order)
    await db_session.flush()
    db_session.add(Cargo(order_id=assigned_order.id, weight=5.0, volume=0.01))
    db_session.add(
        OrderLogistics(
            order_id=assigned_order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=d_addr.id,
            courier_id=cour_u.id,
            requested_pickup_from=now + timedelta(hours=2),
            requested_pickup_to=now + timedelta(hours=4),
        )
    )
    db_session.add(
        Payment(
            order_id=assigned_order.id,
            amount=500.0 + SERVICE_FEE,
            payment_method=PaymentMethod.CARD,
            paid_at=now,
        )
    )
    await db_session.commit()

    cour_headers = {
        "Authorization": f"Bearer {create_access_token(cour_u.id, [UserRole.courier])}"
    }
    stats_30d = await client.get(
        "/api/v1/couriers/me/stats?period=last_month", headers=cour_headers
    )
    assert stats_30d.status_code == 200, stats_30d.text
    assert stats_30d.json() == {
        "period": "last_month",
        "deliveries_count": 22,
        "total_earnings": 2800.0,
        "paid_earnings": 1800.0,
        "service_fee": SERVICE_FEE,
    }

    stats_all = await client.get(
        "/api/v1/couriers/me/stats?period=all", headers=cour_headers
    )
    assert stats_all.status_code == 200, stats_all.text
    assert stats_all.json() == {
        "period": "all",
        "deliveries_count": 23,
        "total_earnings": 3100.0,
        "paid_earnings": 2100.0,
        "service_fee": SERVICE_FEE,
    }
