"""FHIR Interop Engine FastAPI application."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.api.routes.interop import router as interop_router

app = FastAPI(
    title="FHIR Interop Engine",
    description="HL7 v2.5.1 to FHIR R4 interoperability API.",
    version="0.1.0",
)

app.include_router(interop_router)


@app.get("/health", tags=["Operations"])
async def health() -> JSONResponse:
    """Return the application health status."""

    return JSONResponse(
        status_code=200,
        content={"status": "ok"},
    )
