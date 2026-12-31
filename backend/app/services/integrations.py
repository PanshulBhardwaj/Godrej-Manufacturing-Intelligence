"""Connections to other systems. Incoming only: they fetch files or records and pass them through the same checks as a manual upload.

Two adapters: `https` calls an address that returns CSV, Excel or a JSON list; `folder` reads the newest file in a drop folder (what most ERP
systems can export to). Hosts and the folder must be allowed in the server's environment, so nobody can point the server at an internal
address from the screen. Secrets stay in environment variables; only the variable's name is stored. Nothing is ever written to the other system.
"""
from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import uuid
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AuditLog, Integration, IntegrationRun, Setting, UploadBatch
from . import analytics as an
from . import bizdata
from . import ingestion as ing
from .analytics import ApiError

SYSTEMS = {"erp": "ERP", "mes": "Manufacturing execution (MES)", "procurement": "Procurement", "inventory": "Inventory", "logistics": "Logistics", "finance": "Finance"}
MAX = 25 * 1024 * 1024


def check(db: Session, v: dict) -> dict:
    s = get_settings()
    if v["system"] not in SYSTEMS or v["kind"] not in bizdata.KINDS or v["adapter"] not in ("https", "folder"):
        raise ApiError(422, "bad_integration", "Choose a system, a kind of data and a way to connect.")
    if v.get("secret_env") and not re.fullmatch(r"INTEGRATION_[A-Z0-9_]{1,60}", v["secret_env"]):
        raise ApiError(422, "bad_secret_name", "The name of the secret must start with INTEGRATION_. Put the secret itself in the server's environment, never here.")
    if v["adapter"] == "https":
        ok = {h.strip().lower() for h in s.integration_hosts.split(",") if h.strip()}
        try:
            u = urlparse(v["address"]); host = f"{u.hostname}:{u.port}" if u.port else u.hostname
        except ValueError:
            raise ApiError(422, "bad_address", "This address is not written correctly.") from None
        if u.username or u.password:
            raise ApiError(422, "secret_in_address", "Do not put a name or password in the address.")
        if not host or host.lower() not in ok:
            raise ApiError(422, "host_not_allowed", f"This server may not call {host or 'that address'}. Add it to INTEGRATION_HOSTS in the server's environment.")
        if u.scheme != "https" and not (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost") and not s.production):
            raise ApiError(422, "https_only", "Use an https address.")
    else:
        _folder(v["address"])
    an.resolve_dataset(db, v["dataset_id"])
    return v


def _folder(sub: str) -> Path:
    root = get_settings().integration_folder
    if not root:
        raise ApiError(422, "no_folder", "No folder is allowed yet. Set INTEGRATION_FOLDER in the server's environment.")
    base = Path(root).resolve(); p = (base / sub).resolve()
    if p != base and base not in p.parents or not p.is_dir():
        raise ApiError(422, "bad_folder", "That folder does not exist inside the allowed folder.")
    return p


def _fetch(i: Integration) -> tuple[bytes, str]:
    if i.adapter == "folder":
        fs = sorted((f for f in _folder(i.address).iterdir() if f.is_file() and not f.is_symlink() and f.suffix.lower() in (".csv", ".xlsx")), key=lambda f: f.stat().st_mtime)
        if not fs:
            raise ApiError(404, "empty", "The folder has no CSV or Excel file.")
        if fs[-1].stat().st_size > MAX:
            raise ApiError(413, "file_too_large", "The file is larger than 25 MB.")
        return fs[-1].read_bytes(), fs[-1].name
    secret = os.environ.get(i.secret_env or "")
    if i.secret_env and not secret:
        raise ApiError(422, "no_secret", f"{i.secret_env} is not set on the server.")
    with httpx.stream("GET", i.address, headers={"Authorization": f"Bearer {secret}"} if secret else {}, timeout=30, follow_redirects=False) as r:
        if r.status_code != 200:
            raise ApiError(502, "remote_error", f"The other system answered with {r.status_code}.")
        data = b""
        for part in r.iter_bytes():
            data += part
            if len(data) > MAX:
                raise ApiError(413, "file_too_large", "The answer is larger than 25 MB.")
        kind = r.headers.get("content-type", "")
    if data[:2] == b"PK":
        return data, "download.xlsx"
    if "json" in kind or data.lstrip()[:1] in (b"[", b"{"):
        try:
            j = json.loads(data)
            j = j if isinstance(j, list) else next(v for v in j.values() if isinstance(v, list))
            return pd.DataFrame(j).to_csv(index=False).encode(), "download.csv"
        except (ValueError, StopIteration, TypeError):
            raise ApiError(502, "bad_answer", "The answer is not a list of records.") from None
    return data, "download.csv"


def sync(db: Session, i: Integration, actor: str, before_import=lambda: None) -> IntegrationRun:
    """One attempt. It always leaves a record, and it imports only when no person needs to look first. `before_import` can stop it by raising an ApiError."""
    s, up = get_settings(), None
    try:
        check(db, {k: getattr(i, k) for k in ("system", "kind", "adapter", "address", "secret_env", "dataset_id")})       # the allowed list may have changed since it was saved
        data, name = _fetch(i)
        if name.lower().endswith(".xlsx"):
            ing.safe_zip(data)
        sha = ing.sha256(data)
        if db.scalar(select(UploadBatch.id).where(UploadBatch.sha256 == sha, UploadBatch.dataset_id == i.dataset_id, UploadBatch.status == "imported")):
            r = IntegrationRun(integration_id=i.id, status="nothing_new", detail="The file is the same as last time.")
        else:
            path = s.upload_path / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
            path.write_bytes(data)
            up = UploadBatch(file_name=f"{i.name}: {name}"[:200], stored_path=str(path), sha256=sha, uploaded_by=actor, dataset_id=None)
            db.add(up); db.flush()
            df, _ = ing.read_table(str(path), None, s.max_upload_rows)
            up.row_count = len(df); db.add(AuditLog(action="file_upload", actor=actor, detail={"upload_id": up.id, "file": up.file_name, "rows": len(df), "integration_id": i.id})); db.commit()
            m = i.mapping or {f: x["column"] for f, x in bizdata.suggest(i.kind, df, bizdata.fields_of(db, i.kind)).items() if x["level"] == "high"}
            v = bizdata.check(db, i.kind, df, m, i.dataset_id)
            real = [x for x in v["issues"] if x["code"] not in ("already_there",)]
            if not v["good"] and not real:
                r = IntegrationRun(integration_id=i.id, status="nothing_new", detail="Every record is already here.", upload_id=up.id)
            elif v["approvals"] or len(real) > 0.05 * v["rows"] or not v["good"]:
                why = v["approvals"][0]["what"] if v["approvals"] else f"{len(real)} of {v['rows']} rows have problems. First: {real[0]['message']}"
                r = IntegrationRun(integration_id=i.id, status="needs_review", detail=why, upload_id=up.id)
            else:
                before_import()                       # the other system may have taken so long that nobody waits any more
                o = bizdata.import_rows(db, up, i.kind, df, m, i.dataset_id, [], actor)
                r = IntegrationRun(integration_id=i.id, status="imported", detail=f"{o['imported']:,} records added.", upload_id=up.id)
    except (ApiError, httpx.HTTPError, OSError) as x:
        db.rollback()
        kept, personal = up is not None and up in db, getattr(x, "code", "") == "personal_data"        # a file that could not even be read has no record
        if up is not None and (personal or not kept):                      # do not keep a file with names or bank details
            Path(up.stored_path).unlink(missing_ok=True)
        if kept and personal:
            up.status = "refused"
        r = IntegrationRun(integration_id=i.id, status="failed", detail=x.message if isinstance(x, ApiError) else "The other system could not be reached.", upload_id=up.id if kept else None)
    db.add(r); db.add(AuditLog(action="integration_sync", actor=actor, detail={"id": i.id, "status": r.status, "upload_id": r.upload_id, "outcome": "failed" if r.status == "failed" else "success"})); db.commit()
    return r


# ---------------- e-mail ----------------
def mail_settings(db: Session) -> dict:
    row = db.get(Setting, "email")
    s = get_settings()
    return {"enabled": False, "to": [], **(row.value if row else {}), "ready": bool(s.smtp_host and s.smtp_from)}


def set_mail(db: Session, enabled: bool, to: list[str], actor: str) -> dict:
    to = [x.strip() for x in to if x.strip()]
    if len(to) > 20 or any(not re.fullmatch(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+", x) for x in to):
        raise ApiError(422, "bad_address", "Enter up to 20 valid e-mail addresses.")
    if enabled and not (to and mail_settings(db)["ready"]):
        raise ApiError(422, "mail_not_ready", "Add a recipient, and set SMTP_HOST and SMTP_FROM on the server first.")
    row = db.get(Setting, "email") or Setting(key="email", value={})
    old = {"enabled": False, "to": [], **row.value}
    row.value = {"enabled": enabled, "to": to}
    db.add(row); db.add(AuditLog(action="email_settings", detail={"enabled": enabled, "recipients": len(to), "before": old, "after": row.value}, actor=actor)); db.commit()
    return mail_settings(db)


def send(db: Session, subject: str, body: str) -> int:
    m, s = mail_settings(db), get_settings()
    if not (m["enabled"] and m["ready"] and m["to"]):
        return 0
    e = EmailMessage()
    e["Subject"], e["From"], e["To"] = re.sub(r"[\r\n]+", " ", subject)[:150], s.smtp_from, s.smtp_from
    e.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as c:
        c.ehlo()
        if c.has_extn("starttls"):
            c.starttls(context=ssl.create_default_context()); c.ehlo()
        elif s.production or s.smtp_password:
            raise ApiError(502, "mail_not_secure", "The mail server does not offer an encrypted connection, so nothing was sent.")
        if s.smtp_user:
            c.login(s.smtp_user, s.smtp_password)
        c.send_message(e, to_addrs=m["to"])                       # recipients do not see each other
    db.add(AuditLog(action="email_sent", detail={"subject": e["Subject"], "recipients": len(m["to"])}, actor="system")); db.commit()
    return len(m["to"])


def active(db: Session, ds_id: int | None):
    return db.scalars(select(Integration).where(Integration.enabled.is_(True), Integration.dataset_id == ds_id).order_by(Integration.id)).all()
