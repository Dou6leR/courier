from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.couriers.services.courier_service import CourierService
from api.v1.couriers.services.route_planner_service import (
    LVIV_TZ,
    STOP_DURATION,
    compute_stop_etas,
    find_violating_order_ids,
)
from api.v1.orders.services.assignment_service import AssignmentService
from core.auth.password import hash_password
from core.debug_clock import set_override
from core.models.address import Address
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
from core.routing import (
    OptimizationInput,
    RouteInfeasibleError,
    RouteOptimizer,
    RouteStop,
    haversine_km,
)


def test_haversine_antipodal_and_initial_capacity_guard() -> None:
    d = haversine_km(0.0, 0.0, 0.0, 180.0)
    assert d > 0

    inp = OptimizationInput(
        start_lat=49.84,
        start_lon=24.02,
        pending_deliveries=(
            RouteStop(
                type="delivery",
                order_id=1,
                lat=49.85,
                lon=24.03,
                weight_kg=25.0,
                volume_m3=0.1,
            ),
        ),
        initial_load_weight=25.0,
        initial_load_volume=0.1,
        max_weight=20.0,
        max_volume=0.5,
    )
    with pytest.raises(RouteInfeasibleError):
        RouteOptimizer.build_route(inp)


def test_window_checks_require_both_pickup_and_delivery_within_window() -> None:
    base = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)
    stops = [
        RouteStop(type="pickup", order_id=1, lat=49.84, lon=24.02, weight_kg=1, volume_m3=0.01),
        RouteStop(type="delivery", order_id=1, lat=49.88, lon=24.08, weight_kg=1, volume_m3=0.01),
    ]
    windows = {1: (base, base + timedelta(hours=2))}

    # Short in-city route fits both pickup and delivery inside 2-hour window
    short_etas = compute_stop_etas(base, stops, [0.5, 2.0], windows)
    assert short_etas[1][1] > short_etas[0][1] + STOP_DURATION
    assert find_violating_order_ids(short_etas, windows) == set()

    # Long route pushes delivery ETA past window_to -> flagged as violation
    long_etas = compute_stop_etas(base, stops, [0.5, 40.0], windows)
    assert long_etas[1][1] > windows[1][1]
    assert find_violating_order_ids(long_etas, windows) == {1}


async def test_try_assign_enforces_2h_window_for_pickup_and_delivery(
    db_session: AsyncSession,
) -> None:
    fixed_now = datetime(2026, 11, 26, 9, 0, tzinfo=LVIV_TZ)
    set_override(fixed_now)

    s_u = User(
        full_name="S", phone="+380992000001", email="rs@ex.com", password_hash=hash_password("p")
    )
    r_u = User(
        full_name="R", phone="+380992000002", email="rr@ex.com", password_hash=hash_password("p")
    )
    c_u = User(
        full_name="C", phone="+380992000003", email="rc@ex.com", password_hash=hash_password("p")
    )
    tr = Transport(model="Car", type=TransportType.CAR, max_weight=200.0, max_volume=1.0)
    db_session.add_all([s_u, r_u, c_u, tr])
    await db_session.flush()
    db_session.add_all(
        [
            Client(user_id=s_u.id),
            Client(user_id=r_u.id),
            Courier(
                user_id=c_u.id,
                transport_id=tr.id,
                is_available=True,
                last_known_lat=49.84,
                last_known_lon=24.02,
            ),
        ]
    )
    p_addr = Address(city="Львів", street="P", building="1", lat=49.841, lon=24.021)
    far_d_addr = Address(city="Львів", street="Far", building="2", lat=50.10, lon=24.30)
    near_d_addr = Address(city="Львів", street="Near", building="3", lat=49.848, lon=24.035)
    db_session.add_all([p_addr, far_d_addr, near_d_addr])
    await db_session.flush()

    # 1) Far delivery exceeds 2h window -> must NOT be assigned
    far_order = Order(
        status=OrderStatus.PENDING,
        is_confirmed=True,
        created_by_user_id=s_u.id,
        sender_id=s_u.id,
        recipient_id=r_u.id,
    )
    db_session.add(far_order)
    await db_session.flush()
    db_session.add(Cargo(order_id=far_order.id, weight=5.0, volume=0.02))
    db_session.add(
        OrderLogistics(
            order_id=far_order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=far_d_addr.id,
            requested_pickup_from=fixed_now,
            requested_pickup_to=fixed_now + timedelta(hours=2),
        )
    )
    db_session.add(
        Payment(order_id=far_order.id, amount=170.0, payment_method=PaymentMethod.CASH)
    )

    # 2) Near delivery fits inside 2h window -> MUST be assigned
    near_order = Order(
        status=OrderStatus.PENDING,
        is_confirmed=True,
        created_by_user_id=s_u.id,
        sender_id=s_u.id,
        recipient_id=r_u.id,
    )
    db_session.add(near_order)
    await db_session.flush()
    db_session.add(Cargo(order_id=near_order.id, weight=5.0, volume=0.02))
    db_session.add(
        OrderLogistics(
            order_id=near_order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=near_d_addr.id,
            requested_pickup_from=fixed_now,
            requested_pickup_to=fixed_now + timedelta(hours=2),
        )
    )
    db_session.add(
        Payment(order_id=near_order.id, amount=170.0, payment_method=PaymentMethod.CASH)
    )
    await db_session.commit()

    assert await AssignmentService.try_assign(db_session, far_order.id) is None
    assert await AssignmentService.try_assign(db_session, near_order.id) == c_u.id
    await db_session.commit()

    refreshed_far = await db_session.get(Order, far_order.id)
    refreshed_near = await db_session.get(Order, near_order.id)
    assert refreshed_far is not None and refreshed_far.status == OrderStatus.PENDING
    assert refreshed_near is not None and refreshed_near.status == OrderStatus.ASSIGNED


async def test_midnight_delivery_allowed(db_session: AsyncSession) -> None:
    yesterday_pickup = datetime(2026, 11, 25, 23, 30, tzinfo=LVIV_TZ)
    after_midnight = datetime(2026, 11, 26, 0, 15, tzinfo=LVIV_TZ)
    set_override(after_midnight)

    s_u = User(
        full_name="S", phone="+380993000001", email="ms@ex.com", password_hash=hash_password("p")
    )
    r_u = User(
        full_name="R", phone="+380993000002", email="mr@ex.com", password_hash=hash_password("p")
    )
    c_u = User(
        full_name="C", phone="+380993000003", email="mc@ex.com", password_hash=hash_password("p")
    )
    tr = Transport(model="Bike", type=TransportType.BIKE, max_weight=20.0, max_volume=0.2)
    db_session.add_all([s_u, r_u, c_u, tr])
    await db_session.flush()
    db_session.add_all(
        [
            Client(user_id=s_u.id),
            Client(user_id=r_u.id),
            Courier(
                user_id=c_u.id,
                transport_id=tr.id,
                is_available=True,
                last_known_lat=49.84,
                last_known_lon=24.02,
            ),
        ]
    )
    p_addr = Address(city="Львів", street="P", building="1", lat=49.841, lon=24.021)
    d_addr = Address(city="Львів", street="D", building="2", lat=49.845, lon=24.03)
    db_session.add_all([p_addr, d_addr])
    await db_session.flush()

    order = Order(
        status=OrderStatus.PICKED_UP,
        is_confirmed=True,
        created_by_user_id=s_u.id,
        sender_id=s_u.id,
        recipient_id=r_u.id,
    )
    db_session.add(order)
    await db_session.flush()
    db_session.add(Cargo(order_id=order.id, weight=2.0, volume=0.01))
    db_session.add(
        OrderLogistics(
            order_id=order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=d_addr.id,
            courier_id=c_u.id,
            requested_pickup_from=yesterday_pickup,
            requested_pickup_to=yesterday_pickup + timedelta(hours=2),
            actual_pickup_time=yesterday_pickup + timedelta(minutes=10),
        )
    )
    db_session.add(
        Payment(order_id=order.id, amount=159.0, payment_method=PaymentMethod.CASH)
    )
    db_session.add(
        CourierRouteStop(
            courier_id=c_u.id,
            plan_date=yesterday_pickup.date(),
            seq=0,
            order_id=order.id,
            stop_type=RouteStopType.DELIVERY,
            estimated_arrival_time=after_midnight,
        )
    )
    await db_session.commit()

    out = await CourierService.update_status(
        db_session, order.id, c_u.id, OrderStatus.DELIVERED
    )
    assert out.status == OrderStatus.DELIVERED


def test_rank_candidates_weighted_scoring_and_unrated_fallback() -> None:
    t0 = datetime(2026, 11, 26, 11, 0, tzinfo=LVIV_TZ)

    # 1) High rating wins over slightly earlier ETA (3 min) at equal effective_load
    ranked_rating = AssignmentService._rank_candidates(
        [
            (10, t0 + timedelta(minutes=2), 2.0, 1.0),
            (20, t0 + timedelta(minutes=5), 5.0, 1.0),
        ]
    )
    assert ranked_rating[0][3] == 20

    # 2) Much faster ETA (-55 min) outweighs moderate effective_load difference (0.5)
    ranked_eta = AssignmentService._rank_candidates(
        [
            (10, t0 + timedelta(minutes=60), 5.0, 1.0),
            (20, t0 + timedelta(minutes=5), 5.0, 1.5),
        ]
    )
    assert ranked_eta[0][3] == 20

    # 3) Unrated newcomer (rating_avg=0 -> neutral 4.0) beats low rating (2.0) and trails 4.9
    ranked_newcomer = AssignmentService._rank_candidates(
        [
            (1, t0, 2.0, 0.0),
            (2, t0, 0.0, 0.0),
            (3, t0, 4.9, 0.0),
        ]
    )
    assert [row[3] for row in ranked_newcomer] == [3, 2, 1]


async def test_try_assign_weighted_rating_breaks_close_eta(
    db_session: AsyncSession,
) -> None:
    fixed_now = datetime(2026, 11, 26, 9, 0, tzinfo=LVIV_TZ)
    set_override(fixed_now)

    s_u = User(
        full_name="S", phone="+380994000001", email="ws@ex.com", password_hash=hash_password("p")
    )
    r_u = User(
        full_name="R", phone="+380994000002", email="wr@ex.com", password_hash=hash_password("p")
    )
    c_low = User(
        full_name="C Low", phone="+380994000003", email="wc1@ex.com", password_hash=hash_password("p")
    )
    c_high = User(
        full_name="C High",
        phone="+380994000004",
        email="wc2@ex.com",
        password_hash=hash_password("p"),
    )
    tr = Transport(model="Bike", type=TransportType.BIKE, max_weight=15.0, max_volume=0.2)
    db_session.add_all([s_u, r_u, c_low, c_high, tr])
    await db_session.flush()
    db_session.add_all(
        [
            Client(user_id=s_u.id),
            Client(user_id=r_u.id),
            # Slightly closer (~200 m -> ETA ~1 min earlier), but low rating 1.5
            Courier(
                user_id=c_low.id,
                transport_id=tr.id,
                is_available=True,
                rating_avg=1.5,
                last_known_lat=49.840,
                last_known_lon=24.020,
            ),
            # Slightly farther (~800 m -> ETA ~3 min later), high rating 5.0 -> should win
            Courier(
                user_id=c_high.id,
                transport_id=tr.id,
                is_available=True,
                rating_avg=5.0,
                last_known_lat=49.835,
                last_known_lon=24.015,
            ),
        ]
    )
    p_addr = Address(city="Львів", street="P", building="1", lat=49.842, lon=24.022)
    d_addr = Address(city="Львів", street="D", building="2", lat=49.846, lon=24.028)
    db_session.add_all([p_addr, d_addr])
    await db_session.flush()

    order = Order(
        status=OrderStatus.PENDING,
        is_confirmed=True,
        created_by_user_id=s_u.id,
        sender_id=s_u.id,
        recipient_id=r_u.id,
    )
    db_session.add(order)
    await db_session.flush()
    db_session.add(Cargo(order_id=order.id, weight=2.0, volume=0.01))
    db_session.add(
        OrderLogistics(
            order_id=order.id,
            pickup_address_id=p_addr.id,
            delivery_address_id=d_addr.id,
            requested_pickup_from=fixed_now,
            requested_pickup_to=fixed_now + timedelta(hours=2),
        )
    )
    db_session.add(
        Payment(order_id=order.id, amount=159.0, payment_method=PaymentMethod.CASH)
    )
    await db_session.commit()

    chosen = await AssignmentService.try_assign(db_session, order.id)
    assert chosen == c_high.id
