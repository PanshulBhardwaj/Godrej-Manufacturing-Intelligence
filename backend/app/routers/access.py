"""Users, question rules and the security log. Every route here needs the administrator action (see services/access.ROUTES)."""
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AppUser, AuditLog, Plant
from ..services import access as ac
from ..services.analytics import ApiError
from .common import AdminDep, current

router = APIRouter(prefix="/api", tags=["access and question rules"])


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    a = current(request)
    names = {p.id: p.name for p in db.scalars(select(Plant))}
    return {**a.view(), "pages": ac.pages(a) if a.controlled else list(ac.PAGES), "onboarding": ac.tour(db, a.owner), "plant_names": [names[i] for i in a.plants if i in names] if a.plants is not None else None}


class TourIn(BaseModel):
    status: Literal["in_progress", "completed", "skipped"]


@router.put("/me/tour")
def put_tour(b: TourIn, request: Request, db: Session = Depends(get_db)):
    """How far this person is with the first tour of the app. It belongs to the account, not to the browser."""
    return ac.set_tour(db, current(request).owner, b.status)


class UserIn(BaseModel):
    name: str = Field(min_length=2, max_length=80, pattern=r"\S")       # as long as the history can hold
    role: str
    plant_ids: list[int] = []
    password: str | None = Field(None, max_length=200)


class UserPatch(BaseModel):
    role: str | None = None
    plant_ids: list[int] | None = None
    active: bool | None = None
    new_key: bool = False
    password: str | None = Field(None, max_length=200)
    datasets: list[int] | None = None
    all_datasets: bool = False


@router.get("/access/users")
def users(db: Session = Depends(get_db), _=AdminDep):
    lim, pw = ac.user_datasets(db), set(db.scalars(select(ac.UserCredential.user_id)))
    return [{**ac.user_view(u), "datasets": lim.get(str(u.id)), "password": u.id in pw} for u in db.scalars(select(AppUser).order_by(AppUser.name))]


@router.post("/access/users", status_code=201)
def add_user(b: UserIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """The access key is shown once, here. Only its hash is stored."""
    u, key = ac.add_user(db, b.name, b.role, b.plant_ids, actor)
    if b.password:
        ac.set_password(db, u, b.password, actor)
    db.commit()
    return {**ac.user_view(u), "access_key": key}


@router.patch("/access/users/{uid}")
def change_user(uid: int, b: UserPatch, db: Session = Depends(get_db), actor: str = AdminDep):
    u = db.get(AppUser, uid)
    if not u:
        raise ApiError(404, "not_found", "User not found.")
    key = ac.change_user(db, u, actor, b.role, b.plant_ids, b.active, b.new_key)
    if b.all_datasets or b.datasets is not None:
        ac.set_datasets(db, u, None if b.all_datasets else b.datasets, actor)
    if b.password:
        ac.set_password(db, u, b.password, actor)
    db.commit()
    return {**ac.user_view(u), **({"access_key": key} if key else {})}


@router.get("/access/policy")
def policy(db: Session = Depends(get_db), _=AdminDep):
    return {"policy": ac.get_policy(db), "defaults": ac.DEFAULT_POLICY, "data": ac.DATA, "actions": ac.ACTIONS, "domains": ac.DOMAINS,
            "tools": [{"name": k, "agent": v[0], "what": v[1], "domain": v[2], "needs": v[3], "own_plants": v[4]} for k, v in ac.TOOLSET.items()]}


@router.put("/access/policy")
def put_policy(b: dict, db: Session = Depends(get_db), actor: str = AdminDep):
    return ac.set_policy(db, b, actor)


@router.get("/access/events")
def events(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db), _=AdminDep):
    want = ("security_event", "question_restricted", "access_denied", "question_rules_changed", "user_added", "user_changed", "login_failed", "password_set")
    return [{"id": x.id, "action": x.action, "detail": x.detail, "actor": x.actor, "at": x.ts.isoformat()} for x in db.scalars(select(AuditLog).where(AuditLog.action.in_(want)).order_by(AuditLog.id.desc()).limit(limit))]
