"""Authenticated read-only preview, with the same snapshot lookup as the input page."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.auth import identify
from app.db import engine, verify_target
from app.inputs.service import scope
from app.inputs.versions import read_version

from .engine import ALGORITHM_VERSION, Preview, schedule
from .inputs import InputError, freeze
from .strategies import STRATEGIES

router = APIRouter(prefix="/api/v1/scheduling", tags=["排程试算"])


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    month: str = Field(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")
    input_version: int = Field(ge=1, le=2147483647)
    strategies: list[str] = Field(
        default_factory=lambda: list(STRATEGIES), min_length=1, max_length=3
    )
    algorithm_version: str = ALGORITHM_VERSION


@router.post("/preview")
def preview(request: Request, body: PreviewRequest) -> Preview:
    with engine.begin() as conn:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify_target(conn)
        params = scope(conn, identify(conn, request), body.month)
        tables = read_version(conn, params, body.input_version)
    try:
        data = freeze(body.month, body.input_version, tables)
        return schedule(data, tuple(body.strategies), algorithm_version=body.algorithm_version)
    except InputError as exc:
        raise HTTPException(422, str(exc)) from exc
