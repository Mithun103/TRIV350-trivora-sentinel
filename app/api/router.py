"""Main API router — registers all controllers under /api/v1."""

from fastapi import APIRouter

from app.api.controllers.telemetry import router as telemetry_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(telemetry_router, prefix="/telemetry", tags=["telemetry"])
