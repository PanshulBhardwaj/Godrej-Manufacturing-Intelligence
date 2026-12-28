import re
import uuid
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import AuditLog, DataCorrection, Plant, Product, UploadBatch
from ..services import automation, bizdata
from ..services import ingestion as ing
from ..services.analytics import ApiError
from ..services.reports import XLSX_SAFE, safe_cells
from .common import AdminDep

router = APIRouter(prefix="/api", tags=["data management"])


def _get_upload(db: Session, uid: int) -> UploadBatch:
    up = db.get(UploadBatch, uid)
    if not up:
        raise ApiError(404, "upload_not_found", f"Upload {uid} does not exist.")
    return up


def _safe_zip(data: bytes):
    """An .xlsx is a zip. Refuse one that would unpack to something enormous, or that carries macros."""
    import io
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            inside = z.infolist()
    except zipfile.BadZipFile:
        raise ApiError(422, "corrupt_file", "This does not look like a valid .xlsx file.") from None
    if sum(i.file_size for i in inside) > 400 * 1024 * 1024 or len(inside) > 5000:
        raise ApiError(413, "file_too_large", "This workbook unpacks to more than 400 MB. Save only the sheet you need.")
    if any(i.filename.lower().endswith("vbaproject.bin") for i in inside):
        raise ApiError(415, "macros", "This workbook contains macros. Save it as a normal .xlsx file and upload it again.")


def _load(up: UploadBatch, sheet: str | None = None):
    s = get_settings()
    return ing.read_table(up.stored_path, sheet or up.sheet_name, s.max_upload_rows)


def _preview(db: Session, up: UploadBatch, sheet: str | None = None):
    df, sheets = _load(up, sheet)
    sug = ing.suggest_mapping(df, list(db.scalars(select(Plant))), list(db.scalars(select(Product))))
    prev = df.head(15).astype(object).where(df.head(15).notna(), None)
    used = df.attrs.get("sheet") or sheet or up.sheet_name or (sheets[0] if sheets else None)
    return {"upload_id": up.id, "file_name": up.file_name, "sheet": used, "notes": df.attrs.get("notes", []), "remembered": bizdata.remembered(db, "production", df.columns),
            "sheets": sheets, "row_count": len(df), "columns": list(df.columns),
            "preview_rows": [{k: (None if v is None else str(v)) for k, v in r.items()} for r in prev.to_dict("records")],
            "suggestions": sug["suggestions"], "column_stats": sug["column_stats"],
            "fields": [{"key": k, "label": v["label"], "required": v["required"], "type": v["type"]} for k, v in ing.FIELDS.items()]}


@router.post("/uploads", status_code=201)
async def upload_file(file: UploadFile = File(...), db: Session = Depends(get_db), actor: str = AdminDep):
    s = get_settings()
    name = Path(file.filename or "upload").name
    ext = Path(name).suffix.lower()
    if ext not in ing.ALLOWED_EXT:
        raise ApiError(415, "unsupported_format", f"'{ext or 'no extension'}' files are not supported. Upload CSV or Excel (.xlsx/.xls).")
    data = await file.read(s.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise ApiError(413, "file_too_large", f"File exceeds the {s.max_upload_mb} MB limit.")
    if not data:
        raise ApiError(422, "empty_file", "The file is empty.")
    if ext == ".xlsx" and not data.startswith(b"PK"):
        raise ApiError(422, "corrupt_file", "This does not look like a valid .xlsx file.")
    if ext == ".xlsx":
        _safe_zip(data)
    safe = f"{uuid.uuid4().hex}{ext}"           # never trust client file names for paths
    path = s.upload_path / safe
    path.write_bytes(data)
    up = UploadBatch(file_name=re.sub(r"[^\w.\- ()]", "_", name)[:200], stored_path=str(path), sha256=ing.sha256(data), uploaded_by=actor)
    db.add(up); db.flush()
    try:
        out = _preview(db, up)
    except ApiError:
        path.unlink(missing_ok=True); db.rollback(); raise
    up.row_count = out["row_count"]
    up.sheet_name = out["sheet"]
    db.add(AuditLog(action="file_upload", actor=actor, detail={"upload_id": up.id, "file": up.file_name, "rows": up.row_count}))
    db.commit()
    prior = db.scalar(select(UploadBatch.id).where(UploadBatch.sha256 == up.sha256, UploadBatch.id != up.id, UploadBatch.status == "imported"))
    out["duplicate_of_upload_id"] = prior
    return out


@router.get("/uploads")
def list_uploads(db: Session = Depends(get_db)):
    rows = db.scalars(select(UploadBatch).order_by(UploadBatch.uploaded_at.desc(), UploadBatch.id.desc())).all()
    return [{"id": u.id, "file_name": u.file_name, "dataset_id": u.dataset_id, "uploaded_at": u.uploaded_at.isoformat(),
             "status": u.status, "row_count": u.row_count, "imported_count": u.imported_count, "skipped_count": u.skipped_count,
             "validation": {k: v for k, v in (u.validation_summary or {}).items() if k not in ("refused_rows", "answers", "notes")} or None, "sheet": u.sheet_name} for u in rows]


@router.get("/uploads/{uid}/preview")
def preview(uid: int, sheet: str | None = None, db: Session = Depends(get_db), _=AdminDep):
    return _preview(db, _get_upload(db, uid), sheet)


class MapIn(BaseModel):
    mapping: dict[str, str]
    sheet: str | None = None
    create_missing_master: bool = False
    append_to_dataset_id: int | None = None
    answers: dict[str, Literal["yes", "no"]] = {}        # answers to the questions about unclear figures


class ImportIn(MapIn):
    dataset_name: str
    source: str = "Manual upload"
    data_type: str = "actual"


@router.post("/uploads/{uid}/validate")
def validate_upload(uid: int, b: MapIn, db: Session = Depends(get_db), actor: str = AdminDep):
    up = _get_upload(db, uid)
    if up.status == "imported":
        raise ApiError(409, "already_imported", "This upload was already imported. Upload the file again to re-validate it.")
    df, _ = _load(up, b.sheet)
    v = ing.validate(db, df, b.mapping, b.create_missing_master, b.append_to_dataset_id, b.answers)
    up.status = "validated" if v["can_import"] else "uploaded"
    up.mapping = b.mapping
    up.validation_summary = {"counts": v.get("counts"), "issues_by_code": v.get("issues_by_code")}
    db.commit()
    return ing.public_validation(v)


@router.post("/uploads/{uid}/import")
def import_upload(uid: int, b: ImportIn, db: Session = Depends(get_db), actor: str = AdminDep):
    up = _get_upload(db, uid)
    if up.status in ("imported", "undone"):
        raise ApiError(409, "already_imported", "This upload was already imported.")
    if not b.dataset_name.strip() and not b.append_to_dataset_id:
        raise ApiError(422, "name_required", "Give the dataset a name.")
    if b.sheet:
        up.sheet_name = b.sheet
    df, _ = _load(up, b.sheet)
    before = bizdata.totals(db, b.append_to_dataset_id, "production") if b.append_to_dataset_id else {"rows": 0, "total": 0}
    out = ing.import_upload(db, up, df, b.mapping, dataset_name=b.dataset_name.strip(), source=b.source, data_type=b.data_type,
                             append_to=b.append_to_dataset_id, create_missing=b.create_missing_master, actor=actor, answers=b.answers)
    fixes = bizdata.production_fixes(df, b.mapping)
    bizdata.keep_corrections(db, uid, fixes)
    for a in out.pop("questions"):                       # every answer that changed a meaning is written down with the person
        db.add(DataCorrection(upload_id=uid, row=None, field=a["field"], original=a["what"][:500], corrected=a[a["answer"] or "no"][:500], rule="answered by a person" if a["answer"] else "not answered: left as it was", approved_by=actor if a["answer"] else None))
    bizdata.remember(db, "production", df.columns, b.mapping, actor)
    out["version"], out["corrections"] = bizdata.add_version(db, up.dataset_id, "production", "import", uid, before, actor, out["imported"]).number, len(fixes)
    automation.emit(db, "dataset.imported", f"upload:{uid}", up.dataset_id, {"upload_id": uid}, actor)      # refreshes the automatic reports
    db.commit()
    automation.ENGINE.wake.set()
    return out


@router.post("/uploads/{uid}/validation-report")
def validation_report(uid: int, b: MapIn, format: str = Query("csv", pattern="^(csv|xlsx)$"), db: Session = Depends(get_db), _=AdminDep):
    up = _get_upload(db, uid)
    df, _ = _load(up, b.sheet)
    v = ing.validate(db, df, b.mapping, b.create_missing_master, b.append_to_dataset_id, b.answers)
    issues = pd.DataFrame(v["issues"], columns=["row", "field", "severity", "code", "message", "value"])
    if format == "xlsx":
        import io
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="xlsxwriter", engine_kwargs=XLSX_SAFE) as w:
            pd.DataFrame([("File", up.file_name), ("Rows", v["total_rows"]), *[(k, x) for k, x in v.get("counts", {}).items()]],
                         columns=["Item", "Value"]).to_excel(w, sheet_name="Summary", index=False)
            issues.to_excel(w, sheet_name="Issues", index=False)
        return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="validation_{uid}.xlsx"'})
    body = f"# Validation report for {up.file_name}\n# Counts: {v.get('counts')}\n" + safe_cells(issues).to_csv(index=False)
    return Response(body.encode("utf-8-sig"), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="validation_{uid}.csv"'})


@router.get("/fields")
def fields():
    return [{"key": k, "label": v["label"], "required": v["required"], "type": v["type"]} for k, v in ing.FIELDS.items()]
