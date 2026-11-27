"""alter cargo volume precision, add check constraints, indexes and update triggers

Revision ID: b2c3d4e5f6a0
Revises: a1b2c3d4e5f9
Create Date: 2026-11-26 22:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f6a0"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "order_cargos",
        "volume",
        existing_type=sa.Numeric(10, 2),
        type_=sa.Numeric(10, 3),
        existing_nullable=False,
    )

    op.create_check_constraint(
        "ck_orders_sender_ne_recipient",
        "orders",
        "sender_id <> recipient_id",
    )
    op.create_check_constraint(
        "ck_order_cargos_weight_gt_0",
        "order_cargos",
        "weight > 0",
    )
    op.create_check_constraint(
        "ck_order_cargos_volume_gt_0",
        "order_cargos",
        "volume > 0",
    )
    op.create_check_constraint(
        "ck_transports_max_weight_gt_0",
        "transports",
        "max_weight > 0",
    )
    op.create_check_constraint(
        "ck_transports_max_volume_gt_0",
        "transports",
        "max_volume > 0",
    )
    op.create_check_constraint(
        "ck_payments_amount_gte_0",
        "payments",
        "amount >= 0",
    )
    op.create_check_constraint(
        "ck_order_logistics_pickup_window",
        "order_logistics",
        "requested_pickup_to > requested_pickup_from",
    )

    op.create_index("ix_orders_status", "orders", ["status"])
    op.create_index("ix_orders_created_at", "orders", ["created_at"])
    op.create_index(
        "ix_order_logistics_requested_pickup_from",
        "order_logistics",
        ["requested_pickup_from"],
    )

    op.execute("DROP TRIGGER IF EXISTS trg_recalc_courier_rating ON reviews")
    op.execute("""
        CREATE OR REPLACE FUNCTION fn_recalc_courier_rating_for(p_courier_id INT)
        RETURNS VOID AS $$
        DECLARE
            v_new_avg NUMERIC(3,2);
        BEGIN
            IF p_courier_id IS NOT NULL THEN
                SELECT COALESCE(AVG(r.rating), 0) INTO v_new_avg
                FROM reviews r
                JOIN orders o ON o.id = r.order_id
                JOIN order_logistics ol ON ol.order_id = o.id
                WHERE ol.courier_id = p_courier_id;

                UPDATE couriers SET rating_avg = v_new_avg
                WHERE user_id = p_courier_id;
            END IF;
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION fn_recalc_courier_rating() RETURNS trigger AS $$
        DECLARE
            v_courier_id INT;
        BEGIN
            SELECT ol.courier_id INTO v_courier_id
            FROM order_logistics ol
            WHERE ol.order_id = COALESCE(NEW.order_id, OLD.order_id);

            PERFORM fn_recalc_courier_rating_for(v_courier_id);
            RETURN COALESCE(NEW, OLD);
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_recalc_courier_rating
            AFTER INSERT OR UPDATE OF rating, order_id OR DELETE ON reviews
            FOR EACH ROW EXECUTE FUNCTION fn_recalc_courier_rating();
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION fn_recalc_courier_rating_on_logistics() RETURNS trigger AS $$
        BEGIN
            IF OLD.courier_id IS DISTINCT FROM NEW.courier_id THEN
                PERFORM fn_recalc_courier_rating_for(OLD.courier_id);
                PERFORM fn_recalc_courier_rating_for(NEW.courier_id);
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_recalc_courier_rating_logistics
            AFTER UPDATE OF courier_id ON order_logistics
            FOR EACH ROW EXECUTE FUNCTION fn_recalc_courier_rating_on_logistics();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_recalc_courier_rating_logistics ON order_logistics")
    op.execute("DROP FUNCTION IF EXISTS fn_recalc_courier_rating_on_logistics()")
    op.execute("DROP TRIGGER IF EXISTS trg_recalc_courier_rating ON reviews")
    op.execute("""
        CREATE OR REPLACE FUNCTION fn_recalc_courier_rating() RETURNS trigger AS $$
        DECLARE
            v_courier_id INT;
            v_new_avg NUMERIC(3,2);
        BEGIN
            SELECT ol.courier_id INTO v_courier_id
            FROM order_logistics ol
            WHERE ol.order_id = COALESCE(NEW.order_id, OLD.order_id);

            IF v_courier_id IS NOT NULL THEN
                SELECT COALESCE(AVG(r.rating), 0) INTO v_new_avg
                FROM reviews r
                JOIN orders o ON o.id = r.order_id
                JOIN order_logistics ol ON ol.order_id = o.id
                WHERE ol.courier_id = v_courier_id;

                UPDATE couriers SET rating_avg = v_new_avg
                WHERE user_id = v_courier_id;
            END IF;

            RETURN COALESCE(NEW, OLD);
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_recalc_courier_rating
            AFTER INSERT OR DELETE ON reviews
            FOR EACH ROW EXECUTE FUNCTION fn_recalc_courier_rating();
    """)
    op.execute("DROP FUNCTION IF EXISTS fn_recalc_courier_rating_for(INT)")

    op.drop_index("ix_order_logistics_requested_pickup_from", table_name="order_logistics")
    op.drop_index("ix_orders_created_at", table_name="orders")
    op.drop_index("ix_orders_status", table_name="orders")

    op.drop_constraint("ck_order_logistics_pickup_window", "order_logistics", type_="check")
    op.drop_constraint("ck_payments_amount_gte_0", "payments", type_="check")
    op.drop_constraint("ck_transports_max_volume_gt_0", "transports", type_="check")
    op.drop_constraint("ck_transports_max_weight_gt_0", "transports", type_="check")
    op.drop_constraint("ck_order_cargos_volume_gt_0", "order_cargos", type_="check")
    op.drop_constraint("ck_order_cargos_weight_gt_0", "order_cargos", type_="check")
    op.drop_constraint("ck_orders_sender_ne_recipient", "orders", type_="check")

    op.alter_column(
        "order_cargos",
        "volume",
        existing_type=sa.Numeric(10, 3),
        type_=sa.Numeric(10, 2),
        existing_nullable=False,
    )
