"""Local F07 exercise only. Run on loopback with a single uvicorn process."""

import os
from dataclasses import asdict
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .engine import schedule
from .inputs import freeze

app = FastAPI()
answers: dict[UUID, dict[str, Any]] = {}
lookups: dict[UUID, int] = {}


class Order(BaseModel):
    key: UUID
    strategy: str
    month: str
    version: int
    snapshot: dict[str, Any]


@app.post("/jobs")
async def accept(body: Order, idempotency_key: Annotated[UUID, Header()]) -> None:
    if os.getenv("FORGEPILOT_MODE") != "demo" or body.key != idempotency_key:
        raise HTTPException(403)
    if body.key not in answers:
        data = freeze(body.month, body.version, body.snapshot)
        result = schedule(data, (body.strategy,))
        answers[body.key] = (
            {
                "key": str(body.key),
                "status": "succeeded",
                "rows": [asdict(r) for r in result.candidates[0].rows],
            }
            if result.candidates
            else {"key": str(body.key), "status": "failed"}
        )
        lookups[body.key] = 0
    raise HTTPException(503, "Simulated lost acknowledgment")


@app.get("/jobs/{key}")
async def lookup(key: UUID) -> dict[str, Any]:
    if key not in answers:
        raise HTTPException(404)
    lookups[key] += 1
    if lookups[key] == 1:
        raise HTTPException(404)
    return answers[key]
