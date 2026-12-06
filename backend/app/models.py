"""Database schema.

Design note: operational facts (production, quality, cost, capacity, machine, delivery,
resource) are stored in ONE wide fact table, ``production_records`` (grain: date x plant x
product). Every measure column is nullable so that a dataset which lacks, say, downtime can
still be imported - missing data stays NULL and is never treated as zero. Quality, cost,
capacity, machine and delivery "records" are therefore column groups of this table, which keeps
flexible column mapping simple. Every row carries dataset_id and upload_id for traceability.
"""
from datetime import date, datetime, timezone

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _now():
    return datetime.now(timezone.utc)


class ProductCategory(Base):
    __tablename__ = "product_categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)


class Plant(Base):
    __tablename__ = "plants"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    location: Mapped[str | None] = mapped_column(String(160))
    state: Mapped[str | None] = mapped_column(String(80))
    region: Mapped[str | None] = mapped_column(String(40))
    capabilities: Mapped[list | None] = mapped_column(JSON, default=list)
    registered_capacity_units_per_day: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(30), default="Operational")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    compatibilities = relationship("PlantProduct", back_populates="plant", cascade="all, delete-orphan")


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    brand: Mapped[str | None] = mapped_column(String(80))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("product_categories.id"))
    specifications: Mapped[str | None] = mapped_column(Text)
    required_process: Mapped[str | None] = mapped_column(String(160))
    quality_requirements: Mapped[str | None] = mapped_column(Text)
    min_acceptance_pct: Mapped[float | None] = mapped_column(Float)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    category = relationship("ProductCategory")
    compatibilities = relationship("PlantProduct", back_populates="product", cascade="all, delete-orphan")


class PlantProduct(Base):
    """Configurable plant <-> product compatibility. Never inferred from names."""
    __tablename__ = "plant_products"
    __table_args__ = (UniqueConstraint("plant_id", "product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    is_compatible: Mapped[bool] = mapped_column(Boolean, default=True)
    approval_status: Mapped[str] = mapped_column(String(30), default="Approved")
    daily_capacity_units: Mapped[int | None] = mapped_column(Integer)
    constraints: Mapped[str | None] = mapped_column(Text)
    plant = relationship("Plant", back_populates="compatibilities")
    product = relationship("Product", back_populates="compatibilities")


class Dataset(Base):
    __tablename__ = "datasets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    source: Mapped[str | None] = mapped_column(String(200))
    data_type: Mapped[str] = mapped_column(String(20), default="actual")  # simulated | actual
    description: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class UploadBatch(Base):
    __tablename__ = "upload_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    file_name: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    sheet_name: Mapped[str | None] = mapped_column(String(120))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    status: Mapped[str] = mapped_column(String(20), default="uploaded")  # uploaded|validated|imported|failed
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    mapping: Mapped[dict | None] = mapped_column(JSON)
    validation_summary: Mapped[dict | None] = mapped_column(JSON)
    uploaded_by: Mapped[str | None] = mapped_column(String(80))


class ProductionRecord(Base):
    __tablename__ = "production_records"
    __table_args__ = (Index("ix_pr_ds_date", "dataset_id", "date"),
                      Index("ix_pr_ds_plant", "dataset_id", "plant_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    source_row: Mapped[int | None] = mapped_column(Integer)
    date: Mapped[date] = mapped_column(Date)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    # production
    planned_qty: Mapped[float | None] = mapped_column(Float)
    produced_qty: Mapped[float | None] = mapped_column(Float)
    # quality
    rejected_qty: Mapped[float | None] = mapped_column(Float)
    # cost (currency units; demo data uses INR)
    total_cost: Mapped[float | None] = mapped_column(Float)
    target_unit_cost: Mapped[float | None] = mapped_column(Float)
    energy_cost: Mapped[float | None] = mapped_column(Float)
    labor_cost: Mapped[float | None] = mapped_column(Float)
    # capacity
    capacity_available: Mapped[float | None] = mapped_column(Float)
    # machine
    scheduled_hours: Mapped[float | None] = mapped_column(Float)
    downtime_hours: Mapped[float | None] = mapped_column(Float)
    maintenance_downtime_hours: Mapped[float | None] = mapped_column(Float)
    # delivery
    orders_completed: Mapped[float | None] = mapped_column(Float)
    orders_on_time: Mapped[float | None] = mapped_column(Float)
    lead_time_days: Mapped[float | None] = mapped_column(Float)
    # resources
    material_availability_pct: Mapped[float | None] = mapped_column(Float)
    material_wastage_pct: Mapped[float | None] = mapped_column(Float)
    energy_kwh: Mapped[float | None] = mapped_column(Float)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict | None] = mapped_column(JSON)
    actor: Mapped[str | None] = mapped_column(String(80))


# ---- Phase 2 / 3 tables: schema is in place so no rebuild is needed later. Unused in Phase 1. ----
class Recommendation(Base):
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    request: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)


class OptimizationResult(Base):
    __tablename__ = "optimization_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    request: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
