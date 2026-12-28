from sqlalchemy import create_engine, event
from fastapi import Request
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker, with_loader_criteria

from .config import get_settings

_settings = get_settings()
_is_sqlite = _settings.database_url.startswith("sqlite")

engine = create_engine(
    _settings.database_url,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):  # enforce foreign keys on SQLite
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


@event.listens_for(Session, "do_orm_execute")
def _only_permitted_datasets(state):
    """When a session belongs to a person limited to some datasets, every query is limited too, whoever wrote the query."""
    ids = state.session.info.get("datasets")
    if ids is None or not (state.is_select or state.is_update or state.is_delete) or state.is_column_load:
        return
    for m in Base.registry.mappers:
        c = m.class_
        if c.__tablename__ == "datasets":
            state.statement = state.statement.options(with_loader_criteria(c, c.id.in_(ids)))
        elif "dataset_id" in m.columns:
            state.statement = state.statement.options(with_loader_criteria(c, c.dataset_id.in_(ids)))


def get_db(request: Request = None):
    db = SessionLocal()
    a = getattr(request.state, "access", None) if request is not None else None
    db.info["access"] = a
    if a is not None and a.datasets is not None:
        db.info["datasets"] = a.datasets
    try:
        yield db
    finally:
        db.close()
