import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from miprism_web import auth, datasets, details, explorer, moderation, uploads
from miprism_web.db import connect, query
from miprism_web.errors import Problem, respond
from miprism_web.settings import (
    ASSESSMENT,
    LICENSE,
    MAX_EXPANDED,
    MAX_RUNS,
    MAX_TASKS,
    MAX_UPLOAD,
    POLICY,
    Settings,
)

log = logging.getLogger("uvicorn.error")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()
    app = FastAPI(title="miprism Community Benchmarks", version="0.1.0",
                  openapi_url="/api/v1/openapi.json", docs_url="/api/v1/docs", redoc_url=None)
    app.state.settings = settings
    app.state.engine = connect(settings)
    app.state.upload_gate = uploads.UploadGate()
    app.add_exception_handler(Problem, respond)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        fields = [{"field": "/".join(map(str, item["loc"])), "type": item["type"]}
                  for item in error.errors()]
        return JSONResponse({"error": {
            "code": "request_validation", "message": "Check the request parameters.", "fields": fields,
        }}, 422)

    @app.middleware("http")
    async def audit(request: Request, call_next):
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except SQLAlchemyError as error:
            log.error("Database request failed (%s)", type(error).__name__)
            response = JSONResponse({"error": {
                "code": "storage_unavailable", "message": "Try again later.",
            }}, 503, headers={"Retry-After": "5"})
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        route = getattr(request.scope.get("route"), "path", "unmatched")
        if route not in {"/healthz", "/readyz"}:
            log.info("%s %s %d %.1fms", request.method, route, response.status_code,
                     1000 * (time.perf_counter() - start))
        return response

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/readyz")
    def ready():
        try:
            with app.state.engine.connect() as db:
                row = query(db, "SELECT version_num FROM alembic_version").scalar_one_or_none()
                if row != "0002" or not query(db, "SELECT EXISTS (SELECT 1 FROM catalog_instances)").scalar_one():
                    raise Problem(503, "not_ready", "Storage is initializing.")
        except SQLAlchemyError:
            raise Problem(503, "not_ready", "Storage is initializing.") from None
        return {"status": "ready"}

    @app.get("/api/v1/policy")
    def policy():
        return {
            "version": POLICY, "license": LICENSE, "assessment_version": ASSESSMENT,
            "limits": {"compressed_bytes": MAX_UPLOAD, "expanded_bytes": MAX_EXPANDED,
                       "tasks": MAX_TASKS, "runs": MAX_RUNS},
            "uploads_enabled": settings.uploads_enabled,
        }

    for router in (auth.router, uploads.router, moderation.router, explorer.router, details.router, datasets.router):
        app.include_router(router)
    return app
