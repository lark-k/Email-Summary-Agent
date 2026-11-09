from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.core.db import get_engine, ping

router = APIRouter()
logger = structlog.get_logger(__name__)

CheckStatus = Literal["ok", "unavailable"]


class HealthResponse(BaseModel):
    status: CheckStatus
    version: str
    database: CheckStatus


@router.get("/health", response_model=HealthResponse)
def health(response: Response, engine: Annotated[Engine, Depends(get_engine)]) -> HealthResponse:
    try:
        ping(engine)
        database: CheckStatus = "ok"
    except SQLAlchemyError as exc:
        logger.warning("database_unavailable", error_type=type(exc).__name__)
        database = "unavailable"

    if database != "ok":
        response.status_code = 503
    return HealthResponse(status=database, version=__version__, database=database)
