"""A1 Sand Crusher – sales PDF dashboard. Run: uvicorn app.main:app"""
from __future__ import annotations

import hmac
import io
import os
import secrets
from datetime import date

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import db, ingest, tickets

STATIC = os.path.join(os.path.dirname(__file__), "static")


def _users() -> dict[str, str]:
    """APP_USERS="nayeem:secret1,clerk:secret2". Every user can upload, check and view."""
    raw = os.environ.get("APP_USERS", "")
    out = {}
    for pair in raw.split(","):
        if ":" in pair:
            u, p = pair.split(":", 1)
            out[u.strip()] = p.strip()
    return out


app = FastAPI(title="A1 Sales", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
                   https_only=os.environ.get("COOKIE_SECURE", "0") == "1", same_site="lax", max_age=60 * 60 * 24 * 14)


@app.on_event("startup")
def _start():
    db.init()
    if not _users():
        print("WARNING: APP_USERS is not set - nobody can log in.")


def user(request: Request) -> str:
    u = request.session.get("user")
    if not u or u not in _users():
        raise HTTPException(401, "Please log in")
    return u


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(body: Login, request: Request):
    pw = _users().get(body.username)
    if not pw or not hmac.compare_digest(pw, body.password):
        raise HTTPException(401, "Wrong username or password")
    request.session["user"] = body.username
    return {"user": body.username}


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/api/me")
def me(u: str = Depends(user)):
    return {"user": u}


MAX_UPLOAD = 200 * 1024 * 1024


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...), u: str = Depends(user)):
    results = []
    for f in files:
        data = await f.read()
        if len(data) > MAX_UPLOAD:
            results.append(dict(filename=f.filename, status="too_large"))
            continue
        results.extend(ingest.handle_upload(f.filename or "upload.pdf", data, u))
    return {"results": results}


@app.get("/api/files")
def files(u: str = Depends(user)):
    with db.connect() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT id, filename, kind, date_from, date_to, pages, rows, tonnes, printed_tonnes, printed_cash, check_ok, "
            "unread_lines, status, uploaded_at, uploaded_by FROM files ORDER BY date_from DESC, kind, id DESC")]
    return rows


@app.get("/api/files/{fid}/pdf")
def file_pdf(fid: int, u: str = Depends(user)):
    with db.connect() as c:
        r = c.execute("SELECT filename, stored_name FROM files WHERE id=?", (fid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return FileResponse(os.path.join(db.DATA_DIR, "pdfs", r["stored_name"]), media_type="application/pdf",
                        filename=r["filename"], content_disposition_type="inline")


@app.delete("/api/files/{fid}")
def file_delete(fid: int, u: str = Depends(user)):
    ingest.delete_file(fid)
    return {"ok": True}


def _check_date(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")


@app.get("/api/dashboard")
def dashboard(start: str | None = None, end: str | None = None, u: str = Depends(user)):
    return tickets.dashboard(_check_date(start), _check_date(end))


@app.get("/api/coverage")
def coverage(u: str = Depends(user)):
    return tickets.coverage()


@app.get("/api/tickets")
def list_tickets(start: str | None = None, end: str | None = None, q: str | None = None,
                 category: str | None = None, issues_only: bool = False, u: str = Depends(user)):
    rows = list(tickets.in_range(tickets.build(), _check_date(start), _check_date(end),
                                 category=category or None, include_excluded=True))
    if q:
        ql = q.upper()
        rows = [r for r in rows if ql in " ".join(str(r[k] or "") for k in
                ("ticket", "customer", "vehicle", "product", "transporter", "destination", "invoice_no", "dc_no")).upper()]
    if issues_only:
        rows = [r for r in rows if r["issues"]]
    return rows


class Resolve(BaseModel):
    ticket: int
    field: str
    value: str
    note: str | None = None


@app.post("/api/resolve")
def resolve(body: Resolve, u: str = Depends(user)):
    try:
        tickets.resolve(body.ticket, body.field, body.value.strip(), body.note, u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/resolve/{ticket}/{field}")
def unresolve(ticket: int, field: str, u: str = Depends(user)):
    tickets.unresolve(ticket, field)
    return {"ok": True}


@app.get("/api/export.xlsx")
def export(start: str | None = None, end: str | None = None, u: str = Depends(user)):
    s, e = _check_date(start), _check_date(end)
    rows = list(tickets.in_range(tickets.build(), s, e, category=None, include_excluded=True))
    wb = Workbook()
    ws = wb.active
    ws.title = "Tickets"
    cols = ["ticket", "date", "time", "shift", "customer", "product", "tonnes", "vehicle", "transporter", "destination",
            "pay", "cash_amount", "invoice_no", "dc_no", "permit", "category", "excluded", "date_estimated"]
    ws.append([c.replace("_", " ").title() for c in cols] + ["Open issues"])
    for r in rows:
        ws.append([r[c] for c in cols] + ["; ".join(i["label"] for i in r["issues"])])
    for c in ws[1]:
        c.font = Font(bold=True)
    d = tickets.dashboard(s, e)
    for title, key in (("By customer", "by_customer"), ("By product", "by_product"), ("Daily", "daily")):
        w = wb.create_sheet(title)
        items = d[key]
        if items:
            w.append(list(items[0].keys()))
            for it in items:
                w.append(list(it.values()))
            for c in w[1]:
                c.font = Font(bold=True)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"A1 sales {s or 'all'} to {e or 'all'}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")
