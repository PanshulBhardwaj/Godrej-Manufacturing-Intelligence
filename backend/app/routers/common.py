import hmac
from datetime import date

from fastapi import Cookie, Depends, Header, Query, Request

from ..config import get_settings
from ..database import SessionLocal
from ..models import AuditLog
from ..services import access as ac
from ..services.analytics import ApiError, Filters


def guard(request: Request, x_access_key: str | None = Header(None), x_admin_token: str | None = Header(None), gmi_session: str | None = Cookie(None), x_requested_with: str | None = Header(None)):
    """Runs before every route. While access control is on, a request that is not on the permitted list for this person is refused here."""
    path = request.scope["path"]
    if not path.startswith("/api/") or path in ac.PUBLIC:
        return
    with SessionLocal() as db:
        a = ac.resolve(db, x_access_key, x_admin_token, gmi_session)
        if gmi_session and not x_access_key and a.controlled and request.method not in ac.SAFE and x_requested_with != "gmi":
            raise ApiError(403, "cross_site", "This request did not come from the app.")      # another website cannot add this header
        request.state.access = a
        if a.controlled:
            try:
                ac.check_request(a, request.method, path)
            except ApiError as x:
                db.add(AuditLog(action="access_denied", detail={"method": request.method, "path": path[:200], "reason": x.message}, actor=a.name)); db.commit()
                raise


def current(request: Request) -> ac.Access:
    return request.state.access


def get_filters(request: Request, dataset_id: int | None = Query(None), date_from: date | None = Query(None), date_to: date | None = Query(None),
                plant_ids: str | None = Query(None, description="comma separated"), product_id: int | None = Query(None),
                category_id: int | None = Query(None), upload_id: int | None = Query(None)) -> Filters:
    ids: list[int] = []
    if plant_ids:
        try:
            ids = [int(x) for x in plant_ids.split(",") if x.strip()]
        except ValueError:
            raise ApiError(422, "bad_plant_ids", "plant_ids must be a comma separated list of integers.")
    if date_from and date_to and date_from > date_to:
        raise ApiError(422, "bad_date_range", "date_from must not be after date_to.")
    a = current(request)
    if a.plants is not None and set(ids) - set(a.plants):
        raise ApiError(403, "not_allowed", "That plant is outside your access.")
    return Filters(dataset_id, date_from, date_to, ids, product_id, category_id, upload_id, a.plants, a.hide if ac.rule_for(request.method, request.scope["path"])[3] == ac.BASE else ())


def require_admin(request: Request, x_admin_token: str | None = Header(None)) -> str:
    """Who is making a change. With access control on, guard() has already checked the role; the name goes into the history.
    With it off, the older protection applies: if ADMIN_TOKEN is configured, writes need the matching X-Admin-Token header."""
    a = current(request)
    if a.controlled:
        return a.name
    token = get_settings().admin_token
    if token and not (x_admin_token and hmac.compare_digest(x_admin_token.encode(), token.encode())):
        raise ApiError(401, "unauthorized", "This action needs the admin token (X-Admin-Token). Enter it in Settings.")
    return "admin" if token else "anonymous"


AdminDep = Depends(require_admin)
