"""Sign-in, connections to other systems, e-mail and backups."""
from typing import Literal

from fastapi import APIRouter, Cookie, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import AppUser, AuditLog, Integration, IntegrationRun
from ..services import access as ac
from ..services import automation, backup, integrations
from ..services.analytics import ApiError
from ..services.governance import LIMITER
from .common import AdminDep, current

router = APIRouter(prefix="/api")


class LoginIn(BaseModel):
    name: str = Field(max_length=120)
    password: str = Field(max_length=200)


@router.post("/auth/login", tags=["system"])
def login(b: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    LIMITER.hit(f"login:{request.client.host if request.client else ''}", 20)
    u, tok = ac.login(db, b.name, b.password)
    response.set_cookie(ac.COOKIE, tok, max_age=ac.SESSION_HOURS * 3600, httponly=True, secure=get_settings().production, samesite="strict", path="/")
    return {"name": u.name, "role": u.role}


@router.post("/auth/logout", tags=["system"])
def logout(response: Response, gmi_session: str | None = Cookie(None), db: Session = Depends(get_db)):
    ac.logout(db, gmi_session)
    response.delete_cookie(ac.COOKIE, path="/")
    return {"signed_out": True}


class PasswordIn(BaseModel):
    current: str = Field("", max_length=200)
    new: str = Field(max_length=200)


@router.post("/me/password", tags=["system"])
def my_password(b: PasswordIn, request: Request, db: Session = Depends(get_db)):
    a = current(request)
    if not a.owner.startswith("user:"):
        raise ApiError(409, "no_user", "Sign in as a person first.")
    u = db.get(AppUser, int(a.owner.split(":")[1]))
    c = db.get(ac.UserCredential, u.id)
    LIMITER.hit(f"password:{u.id}", 5)
    if c and not ac.password_ok(b.current, c.password_hash):
        raise ApiError(403, "wrong_password", "The current password is wrong.")
    ac.set_password(db, u, b.new, u.name)
    return {"changed": True}


# ---------- integrations ----------
class IntegrationIn(BaseModel):
    name: str = Field(min_length=2, max_length=120, pattern=r"\S")
    system: str
    adapter: Literal["https", "folder"]
    kind: str
    address: str = Field(max_length=500)
    secret_env: str | None = Field(None, max_length=80)
    dataset_id: int
    mapping: dict[str, str] | None = None
    enabled: bool = False


def _view(db, i: Integration) -> dict:
    r = db.scalars(select(IntegrationRun).where(IntegrationRun.integration_id == i.id).order_by(IntegrationRun.id.desc()).limit(5)).all()
    return {**{k: getattr(i, k) for k in ("id", "name", "system", "adapter", "kind", "address", "secret_env", "dataset_id", "mapping", "enabled")}, "runs": [{"status": x.status, "detail": x.detail, "upload_id": x.upload_id, "at": x.created_at.isoformat()} for x in r]}


def _said(i: Integration) -> dict:
    """For the audit log. The address goes in without its query, where some systems expect a key. secret_env is only the name of a variable."""
    return {**{k: getattr(i, k) for k in ("name", "system", "adapter", "kind", "secret_env", "dataset_id", "mapping", "enabled")}, "address": i.address.split("?")[0].split("#")[0]}


def _find(db, i) -> Integration:
    x = db.get(Integration, i)
    if not x:
        raise ApiError(404, "not_found", "That connection does not exist.")
    return x


@router.get("/integrations", tags=["integrations"])
def list_integrations(db: Session = Depends(get_db)):
    s = get_settings()
    return {"items": [_view(db, i) for i in db.scalars(select(Integration).order_by(Integration.name))], "systems": integrations.SYSTEMS, "hosts": [h.strip() for h in s.integration_hosts.split(",") if h.strip()], "folder": bool(s.integration_folder)}


@router.post("/integrations", status_code=201, tags=["integrations"])
def add_integration(b: IntegrationIn, db: Session = Depends(get_db), actor: str = AdminDep):
    v = integrations.check(db, b.model_dump())
    if db.scalar(select(Integration).where(Integration.name == b.name.strip())):
        raise ApiError(409, "duplicate", "A connection with this name exists.")
    i = Integration(**{**v, "name": b.name.strip()}, created_by=actor)
    db.add(i); db.flush(); db.add(AuditLog(action="integration_added", detail={"id": i.id, "name": b.name, "adapter": b.adapter, "after": _said(i)}, actor=actor)); db.commit()
    return _view(db, i)


@router.put("/integrations/{iid}", tags=["integrations"])
def change_integration(iid: int, b: IntegrationIn, db: Session = Depends(get_db), actor: str = AdminDep):
    i = _find(db, iid)
    old = _said(i)
    for k, v in integrations.check(db, b.model_dump()).items():
        setattr(i, k, v)
    db.add(AuditLog(action="integration_changed", detail={"id": iid, "enabled": b.enabled, "before": old, "after": _said(i)}, actor=actor)); db.commit()
    return _view(db, i)


@router.delete("/integrations/{iid}", tags=["integrations"])
def delete_integration(iid: int, db: Session = Depends(get_db), actor: str = AdminDep):
    i = _find(db, iid)
    db.execute(delete(IntegrationRun).where(IntegrationRun.integration_id == iid))
    db.delete(i); db.add(AuditLog(action="integration_deleted", detail={"id": iid, "name": i.name, "before": _said(i), "after": None}, actor=actor)); db.commit()
    return {"deleted": iid}


@router.post("/integrations/{iid}/sync", tags=["integrations"])
def sync_now(iid: int, db: Session = Depends(get_db), actor: str = AdminDep):
    r = integrations.sync(db, _find(db, iid), actor)
    automation.ENGINE.wake.set()
    return {"status": r.status, "detail": r.detail, "upload_id": r.upload_id}


# ---------- e-mail and backups ----------
class MailIn(BaseModel):
    enabled: bool
    to: list[str] = []


@router.get("/notifications", tags=["system"])
def get_mail(db: Session = Depends(get_db)):
    return integrations.mail_settings(db)


@router.put("/notifications", tags=["system"])
def put_mail(b: MailIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return integrations.set_mail(db, b.enabled, b.to, actor)


@router.get("/system/status", tags=["system"])
def status(db: Session = Depends(get_db)):
    s = get_settings()
    return {"environment": s.environment, "database": "SQLite" if s.database_url.startswith("sqlite") else "PostgreSQL", "scheduler": automation.ENGINE.alive(), "backups": backup.copies(), "backup_here": s.database_url.startswith("sqlite") and s.backup_keep > 0}


@router.post("/system/backup", tags=["system"])
def backup_now(db: Session = Depends(get_db), actor: str = AdminDep):
    p = backup.make()
    if p is None:
        raise ApiError(409, "not_here", "This database is backed up by its host, not by the app.")
    db.add(AuditLog(action="backup", detail={"file": p.name}, actor=actor)); db.commit()
    return {"file": p.name}
