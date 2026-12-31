"""Database schema.

Design note: operational facts (production, quality, cost, capacity, machine, delivery,
resource) are stored in ONE wide fact table, ``production_records`` (grain: date x plant x
product). Every measure column is nullable so that a dataset which lacks, say, downtime can
still be imported - missing data stays NULL and is never treated as zero. Quality, cost,
capacity, machine and delivery "records" are therefore column groups of this table, which keeps
flexible column mapping simple. Every row carries dataset_id and upload_id for traceability.
"""
from datetime import date, datetime, timezone

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, Numeric,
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


# ---- Decision-intelligence release. NEW TABLES ONLY: an existing database is upgraded in place by create_all /
# Alembic 0002 without altering any earlier table. Money columns are exact decimals. ----
Money = Numeric(18, 4)


class PlantProfile(Base):
    """Registration details that go beyond the original plants table (kept 1:1)."""
    __tablename__ = "plant_profiles"
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"), primary_key=True)
    address: Mapped[str | None] = mapped_column(String(300))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    shifts_per_day: Mapped[int | None] = mapped_column(Integer)
    custom: Mapped[dict | None] = mapped_column(JSON, default=dict)
    data_class: Mapped[str] = mapped_column(String(20), default="actual")


class ProductEconomics(Base):
    __tablename__ = "product_economics"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    net_selling_price: Mapped[float | None] = mapped_column(Money)
    units_per_truck: Mapped[int | None] = mapped_column(Integer)
    data_class: Mapped[str] = mapped_column(String(20), default="actual")
    source: Mapped[str | None] = mapped_column(String(200))


class Destination(Base):
    __tablename__ = "destinations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    state: Mapped[str | None] = mapped_column(String(80))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)


class LogisticsLane(Base):
    """Known plant -> destination terms. Lanes without a row are estimated from coordinates."""
    __tablename__ = "logistics_lanes"
    __table_args__ = (UniqueConstraint("plant_id", "destination_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id"))
    mode: Mapped[str] = mapped_column(String(30), default="Road")
    distance_km: Mapped[float] = mapped_column(Float)
    freight_per_truck: Mapped[float] = mapped_column(Money)
    loading_per_truck: Mapped[float] = mapped_column(Money, default=0)
    transit_days: Mapped[int] = mapped_column(Integer)
    data_class: Mapped[str] = mapped_column(String(20), default="actual")
    source: Mapped[str | None] = mapped_column(String(200))


class CustomerOrder(Base):
    __tablename__ = "customer_orders"
    __table_args__ = (Index("ix_co_ds_status", "dataset_id", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    status: Mapped[str] = mapped_column(String(20), default="proposed")  # proposed|approved|rejected|completed|cancelled
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)
    request: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    allocations = relationship("OrderAllocation", back_populates="order", cascade="all, delete-orphan")


class OrderAllocation(Base):
    __tablename__ = "order_allocations"
    __table_args__ = (Index("ix_oa_plant", "plant_id"), Index("ix_oa_order", "order_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    units: Mapped[int] = mapped_column(Integer)
    production_end: Mapped[date] = mapped_column(Date)
    landed_cost: Mapped[float | None] = mapped_column(Money)
    order = relationship("CustomerOrder", back_populates="allocations")


class OrderApproval(Base):
    """One row per approved order. The primary key lets the database itself refuse a second approval of the same order."""
    __tablename__ = "order_approvals"
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"), primary_key=True, autoincrement=False)
    actor: Mapped[str | None] = mapped_column(String(120))
    plan_key: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CapacityLock(Base):
    """One row per dataset. Everything that books or releases capacity updates this row first, so bookings happen one after another."""
    __tablename__ = "capacity_locks"
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"), primary_key=True, autoincrement=False)
    turns: Mapped[int] = mapped_column(Integer, default=0)


class Decision(Base):
    """Closed loop: recommendation -> human decision -> actual outcome."""
    __tablename__ = "decisions"
    __table_args__ = (Index("ix_decisions_ds_status", "dataset_id", "status"), Index("ix_decisions_order", "order_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(40))
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("customer_orders.id"))
    data_class: Mapped[str] = mapped_column(String(20), default="simulated")
    evidence: Mapped[dict | None] = mapped_column(JSON)
    expected_saving: Mapped[float | None] = mapped_column(Money)
    actual_saving: Mapped[float | None] = mapped_column(Money)
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    owner: Mapped[str | None] = mapped_column(String(120))
    due_date: Mapped[date | None] = mapped_column(Date)
    history: Mapped[list | None] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))
    duration_ms: Mapped[int] = mapped_column(Integer)
    tasks: Mapped[list | None] = mapped_column(JSON)
    answer: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---- Automation release. NEW TABLES ONLY (Alembic 0003). Times are UTC. ----
class Automation(Base):
    """Settings of one workflow. What it does is code (services/workflows.py); when and how strictly it runs is data."""
    __tablename__ = "automations"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    schedule: Mapped[dict | None] = mapped_column(JSON)
    on_events: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict | None] = mapped_column(JSON, default=dict)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_by: Mapped[str | None] = mapped_column(String(80))


class AutomationEvent(Base):
    """Something that happened in the app. Stored first and handled later, so a restart cannot lose it."""
    __tablename__ = "automation_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(40))
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    payload: Mapped[dict | None] = mapped_column(JSON)
    actor: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutomationRun(Base):
    __tablename__ = "automation_runs"
    __table_args__ = (Index("ix_ar_status", "status"), Index("ix_ar_auto", "automation", "id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    automation: Mapped[str] = mapped_column(ForeignKey("automations.key"))
    trigger: Mapped[str] = mapped_column(String(20))            # schedule | event | manual
    trigger_note: Mapped[str | None] = mapped_column(String(300))
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | succeeded | partial | failed
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    input: Mapped[dict | None] = mapped_column(JSON)
    config: Mapped[dict | None] = mapped_column(JSON)           # settings at the time, so an old run can be explained
    headline: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    resumes: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(String(80))
    worker: Mapped[str | None] = mapped_column(String(80))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    steps = relationship("AutomationStep", back_populates="run", cascade="all, delete-orphan", order_by="AutomationStep.seq")


class AutomationStep(Base):
    __tablename__ = "automation_steps"
    __table_args__ = (UniqueConstraint("run_id", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("automation_runs.id"))
    seq: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(200))
    actor: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20))
    depends_on: Mapped[list | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="waiting")  # waiting | running | ok | failed | skipped | not_needed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120))
    output: Mapped[dict | None] = mapped_column(JSON)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run = relationship("AutomationRun", back_populates="steps")


class AppUser(Base):
    """A person who may use the system. Only a hash of the access key is stored. (Alembic 0004)"""
    __tablename__ = "app_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    role: Mapped[str] = mapped_column(String(40))
    plant_ids: Mapped[list | None] = mapped_column(JSON)        # only for roles limited to assigned plants
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Conversation(Base):
    """Questions that belong together. `state` is what a follow-up may build on; it is kept here so a browser cannot change it."""
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conv_owner", "owner", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(40))              # user:<id>, or local when access control is off
    title: Mapped[str] = mapped_column(String(200))
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id"))
    state: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    turns = relationship("ConversationTurn", back_populates="conversation", cascade="all, delete-orphan", order_by="ConversationTurn.id")


class ConversationTurn(Base):
    __tablename__ = "conversation_turns"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    conversation = relationship("Conversation", back_populates="turns")


class OrderInbox(Base):
    """An order as it arrived, before anyone has checked it. A checked order becomes a customer_orders row waiting for approval."""
    __tablename__ = "order_inbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20))             # form | file | api
    reference: Mapped[str | None] = mapped_column(String(120))
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    raw: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="received")  # received | recommended | needs_information | cannot_fulfil
    issues: Mapped[list | None] = mapped_column(JSON, default=list)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("customer_orders.id"))
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---- Operations release. NEW TABLES ONLY (Alembic 0005). ----
class SalesRecord(Base):
    """What customers bought. The basis of demand; production is not demand."""
    __tablename__ = "sales_records"
    __table_args__ = (Index("ix_sales_ds", "dataset_id", "product_id", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    date: Mapped[date] = mapped_column(Date)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    region: Mapped[str | None] = mapped_column(String(120))
    units: Mapped[float] = mapped_column(Float)
    revenue: Mapped[float | None] = mapped_column(Float)


class StockRecord(Base):
    """Counted stock on a day, of a product or a raw material."""
    __tablename__ = "stock_records"
    __table_args__ = (Index("ix_stock_ds", "dataset_id", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    date: Mapped[date] = mapped_column(Date)
    plant_id: Mapped[int | None] = mapped_column(ForeignKey("plants.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    item: Mapped[str] = mapped_column(String(160))              # product or material name
    units: Mapped[float] = mapped_column(Float)
    unit_value: Mapped[float | None] = mapped_column(Float)


class PurchaseRecord(Base):
    __tablename__ = "purchase_records"
    __table_args__ = (Index("ix_purchase_ds", "dataset_id", "order_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    order_date: Mapped[date] = mapped_column(Date)
    promised_date: Mapped[date | None] = mapped_column(Date)
    received_date: Mapped[date | None] = mapped_column(Date)
    supplier: Mapped[str] = mapped_column(String(160))
    material: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[float] = mapped_column(Float)
    unit_price: Mapped[float | None] = mapped_column(Float)
    rejected_quantity: Mapped[float | None] = mapped_column(Float)


class EnvironmentRecord(Base):
    """Measured energy, water and waste of one plant for a day or a month. Anything not measured stays empty."""
    __tablename__ = "environment_records"
    __table_args__ = (Index("ix_env_ds", "dataset_id", "plant_id", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    date: Mapped[date] = mapped_column(Date)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    electricity_kwh: Mapped[float | None] = mapped_column(Float)
    renewable_kwh: Mapped[float | None] = mapped_column(Float)     # part of electricity_kwh
    diesel_l: Mapped[float | None] = mapped_column(Float)
    gas_m3: Mapped[float | None] = mapped_column(Float)
    coal_kg: Mapped[float | None] = mapped_column(Float)
    water_m3: Mapped[float | None] = mapped_column(Float)
    water_recycled_m3: Mapped[float | None] = mapped_column(Float)
    waste_kg: Mapped[float | None] = mapped_column(Float)
    waste_recycled_kg: Mapped[float | None] = mapped_column(Float)


class WorkforceRecord(Base):
    """Manpower cost of one group (plant, department, employee category) in one month. Totals only: no person is ever stored."""
    __tablename__ = "workforce_records"
    __table_args__ = (Index("ix_wf_ds", "dataset_id", "plant_id", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    date: Mapped[date] = mapped_column(Date)                       # first day of the month
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    department: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(60))              # Permanent | Contract | any other group in use
    headcount: Mapped[float | None] = mapped_column(Float)
    hours: Mapped[float | None] = mapped_column(Float)             # all hours worked, overtime included
    overtime_hours: Mapped[float | None] = mapped_column(Float)
    wages: Mapped[float | None] = mapped_column(Float)
    allowances: Mapped[float | None] = mapped_column(Float)
    overtime_cost: Mapped[float | None] = mapped_column(Float)
    bonus: Mapped[float | None] = mapped_column(Float)
    employer_contributions: Mapped[float | None] = mapped_column(Float)
    benefits: Mapped[float | None] = mapped_column(Float)
    contract_invoices: Mapped[float | None] = mapped_column(Float)
    training: Mapped[float | None] = mapped_column(Float)
    other: Mapped[float | None] = mapped_column(Float)
    payroll_total: Mapped[float | None] = mapped_column(Float)     # as reported; used to check the parts, never added to them
    extra: Mapped[dict | None] = mapped_column(JSON)               # amounts in categories the company added itself


class DatasetVersion(Base):
    """One change to a dataset. Undoing removes exactly the rows that change added; the source file is kept."""
    __tablename__ = "dataset_versions"
    __table_args__ = (Index("ix_dv_ds", "dataset_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))               # production | sales | stock | purchases | environment
    action: Mapped[str] = mapped_column(String(20))             # import | undo
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    summary: Mapped[dict | None] = mapped_column(JSON)          # rows, dates, totals before and after
    actor: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[str | None] = mapped_column(String(80))


class DataCorrection(Base):
    """A value that was changed while importing. The original is always kept."""
    __tablename__ = "data_corrections"
    id: Mapped[int] = mapped_column(primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("upload_batches.id"), index=True)
    row: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(60))
    original: Mapped[str | None] = mapped_column(Text)
    corrected: Mapped[str | None] = mapped_column(Text)
    rule: Mapped[str] = mapped_column(String(60))
    approved_by: Mapped[str | None] = mapped_column(String(80))  # empty = a safe formatting change that needs no approval


class DecisionOutcome(Base):
    """What really happened after a decision. Kept apart from the estimate so the two can never be mixed up."""
    __tablename__ = "decision_outcomes"
    decision_id: Mapped[int] = mapped_column(ForeignKey("decisions.id"), primary_key=True)
    expected_co2_kg: Mapped[float | None] = mapped_column(Float)
    actual_co2_kg: Mapped[float | None] = mapped_column(Float)
    started_on: Mapped[date | None] = mapped_column(Date)
    completed_on: Mapped[date | None] = mapped_column(Date)
    measured_from: Mapped[date | None] = mapped_column(Date)
    measured_to: Mapped[date | None] = mapped_column(Date)
    basis: Mapped[str | None] = mapped_column(String(40))        # finance | calculated | estimate
    difference_reason: Mapped[str | None] = mapped_column(Text)
    evaluation: Mapped[dict | None] = mapped_column(JSON)        # the system's own reading of the records after the change
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class UserCredential(Base):
    __tablename__ = "user_credentials"
    user_id: Mapped[int] = mapped_column(ForeignKey("app_users.id"), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppSession(Base):
    """A signed-in browser. Only a hash of the cookie is stored."""
    __tablename__ = "app_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Integration(Base):
    """A connection to another system. Secrets are never stored here: `secret_env` names the environment variable that holds one."""
    __tablename__ = "integrations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    system: Mapped[str] = mapped_column(String(30))              # erp | mes | procurement | inventory | logistics | finance
    adapter: Mapped[str] = mapped_column(String(20))             # https | folder
    kind: Mapped[str] = mapped_column(String(20))                # which records it brings
    address: Mapped[str] = mapped_column(String(500))
    secret_env: Mapped[str | None] = mapped_column(String(80))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    mapping: Mapped[dict | None] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(80))


class IntegrationRun(Base):
    __tablename__ = "integration_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("integrations.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))              # imported | nothing_new | needs_review | failed
    detail: Mapped[str | None] = mapped_column(Text)
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---- Root cause release. NEW TABLES ONLY (Alembic 0007). Times of events are local plant time, as written in the source. ----
class ReasonCode(Base):
    """The list of reasons a person may choose from. An administrator can add, rename or switch off entries; entries in use are never deleted."""
    __tablename__ = "reason_codes"
    __table_args__ = (UniqueConstraint("domain", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    domain: Mapped[str] = mapped_column(String(20))              # downtime | delay | defect
    key: Mapped[str] = mapped_column(String(60))
    label: Mapped[str] = mapped_column(String(120))
    words: Mapped[list | None] = mapped_column(JSON, default=list)   # other spellings that mean the same
    flags: Mapped[list | None] = mapped_column(JSON, default=list)   # maintenance | failure | planned | material | quality | machine | supplier | vague
    sort: Mapped[int] = mapped_column(Integer, default=100)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Machine(Base):
    __tablename__ = "machines"
    __table_args__ = (UniqueConstraint("plant_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    code: Mapped[str] = mapped_column(String(60))
    line: Mapped[str | None] = mapped_column(String(80))
    department: Mapped[str | None] = mapped_column(String(80))
    hours_per_day: Mapped[float | None] = mapped_column(Float)   # planned running hours. Needed for the availability of a single machine
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class _Event:
    """Columns every root-cause record has. `reason_state` says why a reason is missing; a missing reason is never filled in."""
    id: Mapped[int] = mapped_column(primary_key=True)
    source_row: Mapped[int | None] = mapped_column(Integer)
    ref: Mapped[str] = mapped_column(String(80))
    production_order: Mapped[str | None] = mapped_column(String(80))
    reason_state: Mapped[str] = mapped_column(String(20), default="not_recorded")   # recorded | unknown | not_recorded | not_applicable | not_supplied | invalid
    reason_text: Mapped[str | None] = mapped_column(String(200))        # what the file said, when it is not on the list
    recorded_cost: Mapped[float | None] = mapped_column(Float)          # money the company itself recorded for this event
    remarks: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[str | None] = mapped_column(String(120))
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class DowntimeEvent(_Event, Base):
    __tablename__ = "downtime_events"
    __table_args__ = (UniqueConstraint("dataset_id", "ref"), Index("ix_de_ds", "dataset_id", "plant_id", "start_at"), Index("ix_de_po", "dataset_id", "production_order"))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"), index=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    reason_id: Mapped[int | None] = mapped_column(ForeignKey("reason_codes.id"))
    reason2_id: Mapped[int | None] = mapped_column(ForeignKey("reason_codes.id"))
    line: Mapped[str | None] = mapped_column(String(80))
    department: Mapped[str | None] = mapped_column(String(80))
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    minutes: Mapped[float] = mapped_column(Float)
    planned: Mapped[bool | None] = mapped_column(Boolean)               # None = the record does not say
    maintenance: Mapped[bool | None] = mapped_column(Boolean)
    failure: Mapped[str | None] = mapped_column(String(120))            # equipment failure category
    severity: Mapped[str | None] = mapped_column(String(20))
    units_lost: Mapped[float | None] = mapped_column(Float)


class OrderDelivery(_Event, Base):
    """One delivered (or open) customer order as the company recorded it. Not the same as customer_orders, which are plans made in this app."""
    __tablename__ = "order_deliveries"
    __table_args__ = (UniqueConstraint("dataset_id", "ref"), Index("ix_od_ds", "dataset_id", "plant_id", "promised_on"), Index("ix_od_po", "dataset_id", "production_order"))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"), index=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    reason_id: Mapped[int | None] = mapped_column(ForeignKey("reason_codes.id"))
    reason2_id: Mapped[int | None] = mapped_column(ForeignKey("reason_codes.id"))
    customer: Mapped[str | None] = mapped_column(String(160))
    quantity: Mapped[float | None] = mapped_column(Float)
    created_on: Mapped[date] = mapped_column(Date)
    promised_on: Mapped[date] = mapped_column(Date)
    dispatched_on: Mapped[date | None] = mapped_column(Date)
    delivered_on: Mapped[date | None] = mapped_column(Date)
    planned_lead_days: Mapped[float | None] = mapped_column(Float)
    department: Mapped[str | None] = mapped_column(String(80))
    supplier: Mapped[str | None] = mapped_column(String(160))


class QualityInspection(_Event, Base):
    __tablename__ = "quality_inspections"
    __table_args__ = (UniqueConstraint("dataset_id", "ref"), Index("ix_qi_ds", "dataset_id", "plant_id", "inspected_at"), Index("ix_qi_po", "dataset_id", "production_order"))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("upload_batches.id"), index=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id"), index=True)
    reason_id: Mapped[int | None] = mapped_column(ForeignKey("reason_codes.id"))      # the defect
    line: Mapped[str | None] = mapped_column(String(80))
    batch: Mapped[str | None] = mapped_column(String(80))
    stage: Mapped[str | None] = mapped_column(String(80))
    severity: Mapped[str | None] = mapped_column(String(20))
    inspected_at: Mapped[datetime] = mapped_column(DateTime)
    inspected: Mapped[float | None] = mapped_column(Float)
    accepted: Mapped[float | None] = mapped_column(Float)
    rejected: Mapped[float] = mapped_column(Float)
    rework_required: Mapped[bool | None] = mapped_column(Boolean)
    reworked: Mapped[float | None] = mapped_column(Float)               # part of rejected
    scrapped: Mapped[float | None] = mapped_column(Float)               # part of rejected


class ImportMapping(Base):
    """Column choices a person confirmed by importing. Offered again only for a file with exactly the same headings."""
    __tablename__ = "import_mappings"
    __table_args__ = (UniqueConstraint("kind", "signature"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    signature: Mapped[str] = mapped_column(String(64))
    mapping: Mapped[dict] = mapped_column(JSON)
    used_by: Mapped[str | None] = mapped_column(String(80))
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CostAssumption(Base):
    """A rupee value or share that management entered. A change adds a row, so the history is complete. The newest row counts."""
    __tablename__ = "cost_assumptions"
    __table_args__ = (Index("ix_ca_key", "key", "plant_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40))
    plant_id: Mapped[int | None] = mapped_column(ForeignKey("plants.id"))
    value: Mapped[float | None] = mapped_column(Float)                  # None = the assumption was withdrawn
    basis: Mapped[str] = mapped_column(String(300))                     # where the figure comes from
    actor: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Investigation(Base):
    """One problem from the moment it was noticed until its result is known. Finding, cause, action, approval and result are separate facts."""
    __tablename__ = "investigations"
    __table_args__ = (Index("ix_inv_ds", "dataset_id", "status"), Index("ix_inv_find", "dataset_id", "finding_key"))
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    domain: Mapped[str] = mapped_column(String(20))                     # downtime | delivery | quality | cross
    finding_key: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="new")
    priority: Mapped[str] = mapped_column(String(10), default="medium")
    owner: Mapped[str | None] = mapped_column(String(120))
    department: Mapped[str | None] = mapped_column(String(80))
    evidence: Mapped[dict | None] = mapped_column(JSON)                 # the finding as it was; never overwritten
    latest: Mapped[dict | None] = mapped_column(JSON)                   # the same finding on newer data
    classification: Mapped[str] = mapped_column(String(30))
    root_cause: Mapped[str | None] = mapped_column(Text)                # written by a person
    cause_level: Mapped[str | None] = mapped_column(String(20))         # suspected | confirmed
    cause_by: Mapped[str | None] = mapped_column(String(80))
    corrective_action: Mapped[str | None] = mapped_column(Text)
    preventive_action: Mapped[str | None] = mapped_column(Text)
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    measure: Mapped[dict | None] = mapped_column(JSON)                  # what is compared before and after
    baseline: Mapped[dict | None] = mapped_column(JSON)                 # frozen when the action is proposed
    target: Mapped[float | None] = mapped_column(Float)
    target_date: Mapped[date | None] = mapped_column(Date)
    implemented_on: Mapped[date | None] = mapped_column(Date)
    resolved_on: Mapped[date | None] = mapped_column(Date)
    resolution: Mapped[str | None] = mapped_column(Text)
    verified: Mapped[dict | None] = mapped_column(JSON)                 # the measured result a person accepted, with name and date
    run_id: Mapped[int | None] = mapped_column(ForeignKey("automation_runs.id"))
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    log = relationship("InvestigationLog", back_populates="investigation", cascade="all, delete-orphan", order_by="InvestigationLog.id")


class InvestigationLog(Base):
    __tablename__ = "investigation_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    actor: Mapped[str | None] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20))                       # status | note | change | evidence
    status: Mapped[str | None] = mapped_column(String(30))
    text: Mapped[str | None] = mapped_column(Text)
    investigation = relationship("Investigation", back_populates="log")


# ================= resources: lines, shifts, calendars, materials, recipes, staff =================
# Set up per plant by the company. Times are the plant's own local time, without a zone. Nothing here is assumed when it is missing.
class _Resource:
    id: Mapped[int] = mapped_column(primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    updated_by: Mapped[str | None] = mapped_column(String(80))


class ProductionLine(_Resource, Base):
    __tablename__ = "production_lines"
    __table_args__ = (Index("ux_line_plant_code", "plant_id", "code", unique=True),)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))


class LineProduct(_Resource, Base):
    """What a line may make, and how fast. A product that is not listed is never put on the line."""
    __tablename__ = "line_products"
    __table_args__ = (Index("ux_line_product", "line_id", "product_id", unique=True),)
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    units_per_hour: Mapped[float] = mapped_column(Float)
    efficiency_pct: Mapped[float] = mapped_column(Float, default=100)
    batch_units: Mapped[int | None] = mapped_column(Integer)
    can_pause: Mapped[bool] = mapped_column(Boolean, default=True)


class WorkShift(_Resource, Base):
    __tablename__ = "work_shifts"
    __table_args__ = (Index("ix_shift_plant", "plant_id"),)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    line_id: Mapped[int | None] = mapped_column(ForeignKey("production_lines.id"))
    name: Mapped[str] = mapped_column(String(60))
    start: Mapped[str] = mapped_column(String(5))
    end: Mapped[str] = mapped_column(String(5))
    weekdays: Mapped[str] = mapped_column(String(30), default="Mon Tue Wed Thu Fri Sat")
    breaks: Mapped[str | None] = mapped_column(String(120))
    rate_pct: Mapped[float] = mapped_column(Float, default=100)
    overtime: Mapped[bool] = mapped_column(Boolean, default=False)
    extra_cost_hour: Mapped[float | None] = mapped_column(Float)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)


class CalendarDay(_Resource, Base):
    """closed: no work (the whole day, or between two times). open: work on a day that is normally free."""
    __tablename__ = "calendar_days"
    __table_args__ = (Index("ix_calendar_dates", "date_from", "date_to"),)
    plant_id: Mapped[int | None] = mapped_column(ForeignKey("plants.id"))
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(10), default="closed")
    start: Mapped[str | None] = mapped_column(String(5))
    end: Mapped[str | None] = mapped_column(String(5))
    reason: Mapped[str | None] = mapped_column(String(160))


class LineStop(_Resource, Base):
    """Planned maintenance or another stop of one line."""
    __tablename__ = "line_stops"
    __table_args__ = (Index("ix_line_stop", "line_id", "starts_at"),)
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    kind: Mapped[str] = mapped_column(String(20), default="maintenance")
    reason: Mapped[str | None] = mapped_column(String(160))


class Changeover(_Resource, Base):
    """From one product to another. Empty = any. A to B and B to A are two records."""
    __tablename__ = "changeovers"
    line_id: Mapped[int | None] = mapped_column(ForeignKey("production_lines.id"))
    from_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    to_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    minutes: Mapped[float] = mapped_column(Float)
    cost: Mapped[float] = mapped_column(Float, default=0)
    note: Mapped[str | None] = mapped_column(String(160))


class Material(_Resource, Base):
    __tablename__ = "materials"
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(30), default="raw")       # raw | packaging | consumable | intermediate
    unit: Mapped[str] = mapped_column(String(10))
    unit_cost: Mapped[float | None] = mapped_column(Float)
    supplier: Mapped[str | None] = mapped_column(String(160))
    lead_days: Mapped[int | None] = mapped_column(Integer)


class MaterialPolicy(_Resource, Base):
    __tablename__ = "material_policies"
    __table_args__ = (Index("ux_policy", "material_id", "plant_id", unique=True),)
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    safety_stock: Mapped[float] = mapped_column(Float, default=0)
    reorder_point: Mapped[float | None] = mapped_column(Float)


class MaterialLot(_Resource, Base):
    __tablename__ = "material_lots"
    __table_args__ = (Index("ix_lot", "dataset_id", "plant_id", "material_id"),)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    batch: Mapped[str] = mapped_column(String(60), default="")
    quantity: Mapped[float] = mapped_column(Float)
    counted_on: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="released")    # released | quarantine | blocked
    location: Mapped[str | None] = mapped_column(String(80))


class MaterialIncoming(_Resource, Base):
    __tablename__ = "material_incoming"
    __table_args__ = (Index("ix_incoming", "dataset_id", "plant_id", "material_id"),)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    quantity: Mapped[float] = mapped_column(Float)
    due_on: Mapped[date] = mapped_column(Date)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    reference: Mapped[str | None] = mapped_column(String(80))


class Recipe(_Resource, Base):
    """What goes into a product, or into an intermediate material. An approved version is never changed, only ended."""
    __tablename__ = "recipes"
    __table_args__ = (Index("ix_recipe_product", "product_id"),)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    material_id: Mapped[int | None] = mapped_column(ForeignKey("materials.id"))
    plant_id: Mapped[int | None] = mapped_column(ForeignKey("plants.id"))
    version: Mapped[str] = mapped_column(String(20))
    output_quantity: Mapped[float] = mapped_column(Float)
    output_is: Mapped[str] = mapped_column(String(10), default="made")     # made = before rejects | good = rejects already included
    status: Mapped[str] = mapped_column(String(10), default="draft")       # draft | approved
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)


class RecipeItem(_Resource, Base):
    __tablename__ = "recipe_items"
    __table_args__ = (Index("ix_recipe_item", "recipe_id"),)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id"))
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"))
    quantity: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(10))
    loss_pct: Mapped[float] = mapped_column(Float, default=0)
    substitute_id: Mapped[int | None] = mapped_column(ForeignKey("materials.id"))


class StaffGroup(_Resource, Base):
    """People per skill and shift. Groups only: no names."""
    __tablename__ = "staff_groups"
    __table_args__ = (Index("ix_staff_plant", "plant_id"),)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("work_shifts.id"))
    skill: Mapped[str] = mapped_column(String(60))
    people: Mapped[int] = mapped_column(Integer)
    absent: Mapped[int] = mapped_column(Integer, default=0)
    cost_hour: Mapped[float | None] = mapped_column(Float)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)


class LabourNeed(_Resource, Base):
    __tablename__ = "labour_needs"
    __table_args__ = (Index("ix_labour_product", "product_id"),)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    line_id: Mapped[int | None] = mapped_column(ForeignKey("production_lines.id"))
    skill: Mapped[str] = mapped_column(String(60))
    people: Mapped[int] = mapped_column(Integer)


class ScheduleSlot(Base):
    """Time on a line that belongs to an approved order. It counts only while the order is approved."""
    __tablename__ = "schedule_slots"
    __table_args__ = (Index("ix_slot_line", "line_id", "starts_at"), Index("ix_slot_order", "order_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"))
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("work_shifts.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    kind: Mapped[str] = mapped_column(String(10), default="make")          # make | changeover
    units: Mapped[float] = mapped_column(Float, default=0)


class MaterialReservation(Base):
    """Material an approved order uses on one day. It is only set aside: what was really used shows in the next stock count,
    so a reservation counts until the day of that count."""
    __tablename__ = "material_reservations"
    __table_args__ = (Index("ux_material_reservation", "order_id", "plant_id", "material_id", "needed_on", unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"))
    recipe_id: Mapped[int | None] = mapped_column(ForeignKey("recipes.id"))
    quantity: Mapped[float] = mapped_column(Float)
    needed_on: Mapped[date] = mapped_column(Date)


# ================= replay of past orders, and savings checked by finance =================
class PastOrder(_Resource, Base):
    """One real decision of the past, as the company recorded it. Used only to compare."""
    __tablename__ = "past_orders"
    __table_args__ = (Index("ux_past_order", "dataset_id", "reference", unique=True),)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    reference: Mapped[str] = mapped_column(String(80))
    decided_on: Mapped[date] = mapped_column(Date)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date | None] = mapped_column(Date)
    making_cost: Mapped[float | None] = mapped_column(Money)
    freight_cost: Mapped[float | None] = mapped_column(Money)
    ready_on: Mapped[date | None] = mapped_column(Date)                    # known only afterwards
    delivered_on: Mapped[date | None] = mapped_column(Date)                # known only afterwards


class ReplayRun(Base):
    __tablename__ = "replay_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str | None] = mapped_column(String(80))
    settings: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)


class SavingCheck(Base):
    """What finance confirmed about a finished decision. The only thing that is ever called a verified saving."""
    __tablename__ = "saving_checks"
    decision_id: Mapped[int] = mapped_column(ForeignKey("decisions.id"), primary_key=True, autoincrement=False)
    baseline_cost: Mapped[float] = mapped_column(Money)
    actual_cost: Mapped[float] = mapped_column(Money)
    adjustments: Mapped[float] = mapped_column(Money, default=0)
    implementation_cost: Mapped[float] = mapped_column(Money, default=0)
    benefit: Mapped[float] = mapped_column(Money)
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    evidence: Mapped[str] = mapped_column(Text)
    verified_by: Mapped[str] = mapped_column(String(80))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


RESOURCE_TABLES = (ProductionLine, LineProduct, WorkShift, CalendarDay, LineStop, Changeover, Material, MaterialPolicy, MaterialLot, MaterialIncoming, Recipe, RecipeItem, StaffGroup, LabourNeed, ScheduleSlot, MaterialReservation, PastOrder, ReplayRun, SavingCheck)
