import hmac
from datetime import date

from fastapi import Depends, Header, Query

from ..config import get_settings
from ..services.analytics import ApiError, Filters


def get_filters(dataset_id: int | None = Query(None), date_from: date | None = Query(None), date_to: date | None = Query(None),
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
    return Filters(dataset_id, date_from, date_to, ids, product_id, category_id, upload_id)


def require_admin(x_admin_token: str | None = Header(None)) -> str:
    """Write-protection. If ADMIN_TOKEN is configured, writes need the matching X-Admin-Token header."""
    token = get_settings().admin_token
    if token and not (x_admin_token and hmac.compare_digest(x_admin_token, token)):
        raise ApiError(401, "unauthorized", "This action needs the admin token (X-Admin-Token). Enter it in Settings.")
    return "admin" if token else "anonymous"


AdminDep = Depends(require_admin)
