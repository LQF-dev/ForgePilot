from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Code = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=32)
]
Amount = Annotated[int, Field(strict=True, ge=0, le=2147483647)]
Kind = Literal["demand", "capacity", "calendar", "priority"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Coded(Input):
    code: Code

    @field_validator("code")
    @classmethod
    def valid_code(cls, value: str) -> str:
        import re

        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,31}", value):
            raise ValueError("编号格式错误")
        return value


class Demand(Coded):
    kind: Literal["demand"]
    quantity: Amount


class Capacity(Coded):
    kind: Literal["capacity"]
    daily_capacity: Amount
    products: list[Code] = Field(min_length=1, max_length=100)

    @field_validator("products")
    @classmethod
    def unique_products(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("产品重复")
        return [cls.valid_code(value) for value in values]


class Calendar(Input):
    kind: Literal["calendar"]
    work_date: date
    is_working: bool = Field(strict=True)

    @field_validator("work_date", mode="before")
    @classmethod
    def iso_date(cls, value: object) -> object:
        import re

        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("日期格式错误")
        return value


class Priority(Coded):
    kind: Literal["priority"]
    priority: Literal["high", "medium", "low"]


Record = Annotated[Demand | Capacity | Calendar | Priority, Field(discriminator="kind")]
