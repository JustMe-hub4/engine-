"""FHIR Interop Engine FastAPI application."""

import logging
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies.auth import APIAuthError
from app.api.routes.interop import router as interop_router
from app.core.database import get_db

logger = logging.getLogger(__name__)

app = FastAPI(
    title="FHIR Interop Engine",
    description="HL7 v2.5.1 to FHIR R4 interoperability API.",
    version="0.1.0",
)


@app.exception_handler(APIAuthError)
async def handle_api_auth_error(
    request: Request,
    exc: APIAuthError,
) -> JSONResponse:
    """Convert authentication failures into FHIR OperationOutcome responses."""

    response = JSONResponse(
        status_code=exc.status_code,
        content={
            "resourceType": "OperationOutcome",
            "issue": [
                {
                    "severity": "error",
                    "code": exc.issue_code,
                    "diagnostics": exc.message,
                }
            ],
        },
        media_type="application/fhir+json",
    )

    if exc.status_code == 401:
        response.headers["WWW-Authenticate"] = "Bearer"

    return response


app.include_router(interop_router)


@app.get("/health", tags=["Operations"])
async def health() -> JSONResponse:
    """Return the application health status."""

    return JSONResponse(
        status_code=200,
        content={"status": "ok"},
    )


@app.get("/ready", tags=["Operations"])
def readiness(db: Annotated[Session, Depends(get_db)]) -> JSONResponse:
    """Check whether the application can reach its database."""

    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        request_id = uuid4().hex
        logger.error(
            "Database readiness check failed: request_id=%s exception_type=%s",
            request_id,
            type(exc).__name__,
        )
        response = JSONResponse(
            status_code=503,
            content={"status": "unavailable"},
        )
        response.headers["X-Request-ID"] = request_id
        return response

    return JSONResponse(
        status_code=200,
        content={"status": "ready"},
    )
