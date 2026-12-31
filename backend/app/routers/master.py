from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AuditLog, Plant, PlantProduct, Product, ProductCategory
from ..services import automation
from ..services.analytics import ApiError
from .common import AdminDep, current

router = APIRouter(prefix="/api/master", tags=["master data"])


def _plant(p: Plant):
    return {"id": p.id, "code": p.code, "name": p.name, "location": p.location, "state": p.state, "region": p.region,
            "capabilities": p.capabilities or [], "registered_capacity_units_per_day": p.registered_capacity_units_per_day,
            "status": p.status, "is_demo": p.is_demo, "notes": p.notes}


def _product(p: Product):
    return {"id": p.id, "code": p.code, "name": p.name, "brand": p.brand, "category_id": p.category_id,
            "category": p.category.name if p.category else None, "specifications": p.specifications,
            "required_process": p.required_process, "quality_requirements": p.quality_requirements,
            "min_acceptance_pct": p.min_acceptance_pct, "is_demo": p.is_demo}


Status = Literal["Operational", "Maintenance", "Shut down", "Planned", "Draft", "Inactive", "Archived"]


class PlantIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=160)
    location: str | None = None
    state: str | None = None
    region: str | None = None
    capabilities: list[str] = []
    registered_capacity_units_per_day: int | None = Field(None, ge=0)
    status: Status = "Operational"
    notes: str | None = None


class PlantPatch(BaseModel):
    name: str | None = None
    location: str | None = None
    state: str | None = None
    region: str | None = None
    capabilities: list[str] | None = None
    registered_capacity_units_per_day: int | None = Field(None, ge=0)
    status: Status | None = None
    notes: str | None = None


class ProductIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=160)
    brand: str | None = None
    category_id: int | None = None
    specifications: str | None = None
    required_process: str | None = None
    quality_requirements: str | None = None
    min_acceptance_pct: float | None = Field(None, gt=0, le=100)


class ProductPatch(ProductIn):
    code: str | None = Field(None, min_length=1, max_length=30)
    name: str | None = Field(None, min_length=1, max_length=160)


class CompatIn(BaseModel):
    plant_id: int
    product_id: int
    is_compatible: bool = True
    approval_status: Literal["Approved", "Trial", "Not approved"] = "Approved"
    daily_capacity_units: int | None = Field(None, ge=0)
    constraints: str | None = None


class CompatPatch(BaseModel):
    is_compatible: bool | None = None
    approval_status: Literal["Approved", "Trial", "Not approved"] | None = None
    daily_capacity_units: int | None = Field(None, ge=0)
    constraints: str | None = None


def _audit(db, action, detail, actor):
    db.add(AuditLog(action=action, detail=detail, actor=actor))


def _set(row, new: dict) -> dict:
    """Changes the record. Returns the old and the new values for the history."""
    old = {k: getattr(row, k) for k in new}
    for k, v in new.items():
        setattr(row, k, v)
    return {"before": old, "after": new}


@router.get("/plants")
def plants(request: Request, db: Session = Depends(get_db)):
    mine = current(request).plants
    return [_plant(p) for p in db.scalars(select(Plant).order_by(Plant.name)) if mine is None or p.id in mine]


@router.post("/plants", status_code=201)
def create_plant(b: PlantIn, db: Session = Depends(get_db), actor: str = AdminDep):
    if db.scalar(select(Plant).where((Plant.code == b.code) | (Plant.name == b.name))):
        raise ApiError(409, "duplicate_plant", "A plant with this code or name already exists.")
    p = Plant(**b.model_dump(), is_demo=False)
    db.add(p); db.flush(); _audit(db, "plant_create", {"id": p.id, "code": b.code, "after": b.model_dump()}, actor); db.commit()
    return _plant(p)


@router.patch("/plants/{pid}")
def patch_plant(pid: int, b: PlantPatch, db: Session = Depends(get_db), actor: str = AdminDep):
    p = db.get(Plant, pid)
    if not p:
        raise ApiError(404, "plant_not_found", "Plant not found.")
    if any(k in b.model_fields_set and not getattr(b, k) for k in ("name", "status")):
        raise ApiError(422, "required", "A plant needs a name and a status.")
    if p.status in ("Draft", "Planned") and b.status not in (None, "Draft", "Planned"):
        from .enterprise import need_ready
        need_ready(db, p)
    new = b.model_dump(exclude_unset=True)
    _audit(db, "plant_update", {"id": pid, **new, **_set(p, new)}, actor); db.commit()
    if {"status", "registered_capacity_units_per_day"} & set(b.model_fields_set):
        automation.changed(db, "capacity", actor)
    return _plant(p)


@router.get("/categories")
def categories(db: Session = Depends(get_db)):
    return [{"id": c.id, "name": c.name} for c in db.scalars(select(ProductCategory).order_by(ProductCategory.name))]


@router.post("/categories", status_code=201)
def create_category(name: str, db: Session = Depends(get_db), actor: str = AdminDep):
    if db.scalar(select(ProductCategory).where(ProductCategory.name == name)):
        raise ApiError(409, "duplicate_category", "Category already exists.")
    c = ProductCategory(name=name); db.add(c); db.flush(); _audit(db, "category_create", {"id": c.id, "after": {"name": name}}, actor); db.commit()
    return {"id": c.id, "name": c.name}


@router.get("/products")
def products(db: Session = Depends(get_db)):
    return [_product(p) for p in db.scalars(select(Product).order_by(Product.name))]


@router.post("/products", status_code=201)
def create_product(b: ProductIn, db: Session = Depends(get_db), actor: str = AdminDep):
    if db.scalar(select(Product).where((Product.code == b.code) | (Product.name == b.name))):
        raise ApiError(409, "duplicate_product", "A product with this code or name already exists.")
    p = Product(**b.model_dump(), is_demo=False)
    db.add(p); db.flush(); _audit(db, "product_create", {"id": p.id, "code": b.code, "after": b.model_dump()}, actor); db.commit()
    return _product(p)


@router.patch("/products/{pid}")
def patch_product(pid: int, b: ProductPatch, db: Session = Depends(get_db), actor: str = AdminDep):
    p = db.get(Product, pid)
    if not p:
        raise ApiError(404, "product_not_found", "Product not found.")
    _audit(db, "product_update", {"id": pid, **_set(p, b.model_dump(exclude_unset=True))}, actor); db.commit()
    return _product(p)


@router.get("/compatibility")
def compat(db: Session = Depends(get_db)):
    return [{"id": c.id, "plant_id": c.plant_id, "plant": c.plant.name, "product_id": c.product_id, "product": c.product.name,
             "is_compatible": c.is_compatible, "approval_status": c.approval_status,
             "daily_capacity_units": c.daily_capacity_units, "constraints": c.constraints}
            for c in db.scalars(select(PlantProduct).order_by(PlantProduct.plant_id, PlantProduct.product_id))]


@router.post("/compatibility", status_code=201)
def create_compat(b: CompatIn, db: Session = Depends(get_db), actor: str = AdminDep):
    if not db.get(Plant, b.plant_id) or not db.get(Product, b.product_id):
        raise ApiError(404, "not_found", "Plant or product does not exist.")
    if db.scalar(select(PlantProduct).where(PlantProduct.plant_id == b.plant_id, PlantProduct.product_id == b.product_id)):
        raise ApiError(409, "duplicate_compat", "This plant-product pair already exists; edit it instead.")
    c = PlantProduct(**b.model_dump()); db.add(c); db.flush(); _audit(db, "compat_create", {"id": c.id, **b.model_dump(), "after": b.model_dump()}, actor); db.commit()
    return {"id": c.id}


@router.patch("/compatibility/{cid}")
def patch_compat(cid: int, b: CompatPatch, db: Session = Depends(get_db), actor: str = AdminDep):
    c = db.get(PlantProduct, cid)
    if not c:
        raise ApiError(404, "not_found", "Compatibility record not found.")
    new = b.model_dump(exclude_unset=True)
    _audit(db, "compat_update", {"id": cid, "plant_id": c.plant_id, "product_id": c.product_id, **new, **_set(c, new)}, actor); db.commit()
    automation.changed(db, "capacity", actor)
    return {"id": c.id, "is_compatible": c.is_compatible, "approval_status": c.approval_status,
            "daily_capacity_units": c.daily_capacity_units}
