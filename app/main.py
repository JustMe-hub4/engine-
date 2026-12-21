"""FHIR Interop Engine FastAPI application."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.dependencies.auth import APIAuthError
from app.api.routes.interop import router as interop_router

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
