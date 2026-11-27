import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.models.enums import OrderStatus, PaymentMethod
from core.schemas.payment import PaymentOut
from core.schemas.review import ReviewOut
from core.schemas.transport import TransportOut

_PHONE_RE = re.compile(r"^\+380\d{9}$")


class AddressIn(BaseModel):
    city: str = Field(min_length=1, max_length=128)
    street: str = Field(min_length=1, max_length=255)
    building: str = Field(min_length=1, max_length=32)
    apartment: str | None = Field(default=None, max_length=32)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)


class AddressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    city: str
    street: str
    building: str
    apartment: str | None
    lat: float | None = None
    lon: float | None = None


class CourierBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    phone: str
    rating_avg: float
    transport: TransportOut | None = None
    last_known_lat: float | None = None
    last_known_lon: float | None = None
    last_location_at: datetime | None = None


class OrderCreateIn(BaseModel):
    my_role: Literal["sender", "recipient"]
    counterparty_phone: str = Field(min_length=13, max_length=13)
    weight: float = Field(gt=0, le=10_000)
    volume: float = Field(gt=0, le=1_000)
    special_instructions: str | None = Field(default=None, max_length=1000)
    requested_pickup_from: datetime
    pickup_address: AddressIn
    delivery_address: AddressIn
    payment_method: PaymentMethod

    @field_validator("counterparty_phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        if not _PHONE_RE.match(v):
            raise ValueError("Телефон має бути у форматі +380XXXXXXXXX")
        return v

    @field_validator("requested_pickup_from")
    @classmethod
    def validate_tz_aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("requested_pickup_from must include timezone offset")
        return v


class OrderConfirmIn(BaseModel):
    pickup_address: AddressIn | None = None
    delivery_address: AddressIn | None = None


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    status: OrderStatus
    is_confirmed: bool
    weight: float
    volume: float
    special_instructions: str | None
    requested_pickup_from: datetime
    requested_pickup_to: datetime
    estimated_pickup_time: datetime | None = None
    estimated_delivery_time: datetime | None = None
    actual_pickup_time: datetime | None = None
    actual_delivery_time: datetime | None = None
    created_at: datetime
    created_by_user_id: int
    sender_user_id: int = Field(validation_alias="sender_id")
    recipient_user_id: int = Field(validation_alias="recipient_id")
    sender_full_name: str | None = None
    sender_phone: str | None = None
    recipient_full_name: str | None = None
    recipient_phone: str | None = None
    pickup_address: AddressOut
    delivery_address: AddressOut
    courier: CourierBrief | None
    payment: PaymentOut | None
    review: ReviewOut | None
