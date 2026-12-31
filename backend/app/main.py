import inspect
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func

from .config import get_settings
from .database import Base, SessionLocal, engine, get_db
from .models import Dataset
from .routers import access, analytics, ops, resources, rootcause, system, automations, data, enterprise, evidence, exports, insights, master, optimize as optimize_router, recommend
from .routers.common import AdminDep, guard
from .services import access as access_rules
from . import warm
from .services import audit, automation, logs, quick, reasons, seed
from .services.access import get_policy
from .services.analytics import ApiError

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("godrej_mi")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logs.setup(settings.log_level, settings.log_format)
    if settings.auto_create_tables:
        Base.metadata.create_all(engine)
    with SessionLocal() as db:
        access_rules.first_admin(db)
    if not settings.admin_token and not settings.production:
        log.warning("ADMIN_TOKEN is not set: write endpoints are open. Set it before sharing this instance.")
    if settings.demo_data:
        with SessionLocal() as db:
            if db.scalar(select(func.count(Dataset.id))) == 0:
                log.info("Empty database: seeding simulated demo data")
                seed.seed_demo(db)
            else:
                seed.ensure_upgrade(db)
    with SessionLocal() as db:
        automation.sync(db)
        reasons.sync(db)
    if settings.automation_worker:
        automation.ENGINE.start()
        quick.start(warm.first)
    yield
    automation.ENGINE.stop()


# Newer FastAPI versions ship optional OpenTelemetry hooks. This app does not use them; switching them off
# avoids clashes with whatever opentelemetry-api version happens to be installed.
_kw = {}
if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
    _kw["telemetry"] = {"tracing": False, "metrics": False, "logs": False}

if settings.production:            # no public map of the API on a deployed system
    _kw.update(docs_url=None, redoc_url=None, openapi_url=None)

app = FastAPI(title="Godrej Manufacturing Intelligence API", version="1.0.0", lifespan=lifespan, dependencies=[Depends(guard)], **_kw,
              description="DEMO ENVIRONMENT - SIMULATED MANUFACTURING DATA. Phase 1: plant performance intelligence.")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["Content-Disposition"])


app.middleware("http")(logs.secure)


@app.exception_handler(ApiError)
async def api_error(request: Request, e: ApiError):
    if e.status == 403:
        await run_in_threadpool(audit.refused, request, e)
    return JSONResponse(status_code=e.status, content={"error": {"code": e.code, "message": e.message, "details": e.details}})


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, e: RequestValidationError):
    return JSONResponse(status_code=422, content={"error": {"code": "invalid_request", "message": "The request is invalid.",
                                                            "details": [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]}})


@app.exception_handler(Exception)
async def unhandled(_: Request, e: Exception):
    log.exception("Unhandled error")
    return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "Something went wrong on the server. See the server log.", "details": None}})


for r in (analytics.router, master.router, data.router, exports.router, recommend.router, optimize_router.router, insights.router, enterprise.router, automations.router, access.router, ops.router, rootcause.router, resources.router, evidence.router, system.router):
    app.include_router(r)


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok", "banner": "DEMO ENVIRONMENT - SIMULATED MANUFACTURING DATA"}


@app.get("/api/health/ready", tags=["system"])
def ready():
    """For the hosting platform: is the database reachable and the scheduler alive?"""
    try:
        with SessionLocal() as db:
            db.execute(select(1))
        ok = True
    except Exception:  # noqa: BLE001
        log.exception("Database not reachable")
        ok = False
    worker = automation.ENGINE.alive() if settings.automation_worker else None
    return JSONResponse(status_code=200 if ok and worker is not False else 503, content={"database": ok, "scheduler": worker})


@app.get("/api/auth/status", tags=["system"])
def auth_status(db=Depends(get_db)):
    return {"write_protected": bool(settings.admin_token), "access_control": get_policy(db)["enabled"], "production": settings.production}


@app.post("/api/admin/reset-demo", tags=["system"])
def reset_demo(db=Depends(get_db), actor: str = AdminDep):
    """Regenerate ONLY the simulated demo datasets. Uploaded datasets are not touched."""
    if settings.production:
        raise ApiError(409, "no_demo_data", "Demo data cannot be created on a pilot or production system.")
    return {"datasets": seed.reset_demo(db, actor)}


_static = Path(settings.static_dir)
if _static.is_dir():  # single-container deployment: serve the built frontend
    app.mount("/assets", StaticFiles(directory=_static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = (_static / path).resolve()
        if path and f.is_file() and _static.resolve() in f.parents:
            return FileResponse(f)
        return FileResponse(_static / "index.html")
