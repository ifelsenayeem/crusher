"""Turning uploaded files into stored rows.

Rules
- A file identical to one already uploaded (same bytes) is skipped.
- A clerk sheet replaces the clerk rows of its day.
- A daily software report replaces the software rows of its day.
- A monthly software report only fills in tickets that no daily report holds,
  so a month is never counted twice.
- A zip (e.g. a WhatsApp export) is opened and every PDF inside is handled.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from datetime import datetime

from . import db
from .parsers import parse_pdf


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def handle_upload(filename: str, data: bytes, user: str) -> list[dict]:
    if filename.lower().endswith(".zip") or data[:4] == b"PK\x03\x04":
        results = []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in sorted(z.infolist(), key=lambda i: i.filename):
                if info.is_dir() or not info.filename.lower().endswith(".pdf"):
                    continue
                if info.file_size > 50 * 1024 * 1024:
                    results.append(dict(filename=info.filename, status="too_large"))
                    continue
                results.append(handle_pdf(os.path.basename(info.filename), z.read(info), user))
        if not results:
            results.append(dict(filename=filename, status="no_pdfs_in_zip"))
        return results
    return [handle_pdf(filename, data, user)]


def handle_pdf(filename: str, data: bytes, user: str) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    with db.connect() as c:
        dup = c.execute("SELECT id, filename FROM files WHERE sha256=?", (sha,)).fetchone()
        if dup:
            return dict(filename=filename, status="duplicate", same_as=dup["filename"])
    if not data.startswith(b"%PDF"):
        return dict(filename=filename, status="not_a_pdf")
    try:
        rep = parse_pdf(io.BytesIO(data))
    except Exception as e:  # damaged or encrypted PDF
        return dict(filename=filename, status="unreadable", error=str(e)[:200])

    stored = f"{sha[:16]}.pdf"
    with open(os.path.join(db.DATA_DIR, "pdfs", stored), "wb") as f:
        f.write(data)

    status = "loaded" if rep.kind != "unknown" else "not_a_report"
    with db.connect() as c:
        cur = c.execute(
            """INSERT INTO files (sha256, filename, stored_name, kind, date_from, date_to, pages, rows, tonnes,
               printed_trips, printed_tonnes, printed_cash, check_ok, unread_lines, status, uploaded_at, uploaded_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sha, filename, stored, rep.kind,
             rep.date_from.isoformat() if rep.date_from else None,
             rep.date_to.isoformat() if rep.date_to else None,
             rep.pages, len(rep.rows), rep.parsed_tonnes,
             rep.printed_trips, rep.printed_tonnes, rep.printed_cash_amount,
             None if rep.check_ok is None else int(rep.check_ok),
             json.dumps(rep.unread_lines), status, _now(), user))
        fid = cur.lastrowid
        day = rep.date_from.isoformat() if rep.date_from else None

        if rep.kind == "clerk" and day:
            old = [r["file_id"] for r in c.execute("SELECT DISTINCT file_id FROM clerk_rows WHERE sheet_date=?", (day,))]
            c.execute("DELETE FROM clerk_rows WHERE sheet_date=?", (day,))
            for r in rep.rows:
                c.execute("DELETE FROM clerk_rows WHERE ticket=?", (r["ticket"],))
                c.execute(
                    """INSERT INTO clerk_rows (ticket, file_id, sheet_date, dc_no, invoice_no, customer, product,
                       transporter, vehicle, destination, royalty_t, net_t, out_at, shift)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["ticket"], fid, day, r["dc_no"], r["invoice_no"], r["customer"], r["product"],
                     r["transporter"], r["vehicle"], r["destination"], r["royalty_t"], r["net_t"],
                     r["out_at"], r["shift"]))
            _mark_replaced(c, old, fid)

        elif rep.kind == "software_daily" and day:
            old = [r["file_id"] for r in c.execute(
                "SELECT DISTINCT file_id FROM soft_rows WHERE report_date=? AND source='daily'", (day,))]
            c.execute("DELETE FROM soft_rows WHERE report_date=? AND source='daily'", (day,))
            for r in rep.rows:
                c.execute("DELETE FROM soft_rows WHERE ticket=?", (r["ticket"],))  # a daily row beats a monthly one
                _insert_soft(c, r, fid, "daily", day)
            _mark_replaced(c, old, fid)

        elif rep.kind == "software_monthly":
            for r in rep.rows:
                have = c.execute("SELECT source FROM soft_rows WHERE ticket=?", (r["ticket"],)).fetchone()
                if have and have["source"] == "daily":
                    continue
                c.execute("DELETE FROM soft_rows WHERE ticket=?", (r["ticket"],))
                _insert_soft(c, r, fid, "monthly", None)

    return dict(filename=filename, status=status, kind=rep.kind, date_from=rep.date_from and rep.date_from.isoformat(),
                date_to=rep.date_to and rep.date_to.isoformat(), rows=len(rep.rows), tonnes=rep.parsed_tonnes,
                check_ok=rep.check_ok, printed_tonnes=rep.printed_tonnes, unread_lines=rep.unread_lines)


def _insert_soft(c, r: dict, fid: int, source: str, day: str | None) -> None:
    c.execute(
        """INSERT INTO soft_rows (ticket, file_id, source, report_date, pay, customer_short, product,
           transporter_short, vehicle, dc_no, net_t, destination_short, amount, permit)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (r["ticket"], fid, source, day, r["pay"], r["customer_short"], r["product"], r["transporter_short"],
         r["vehicle"], r["dc_no"], r["net_t"], r["destination_short"], r["amount"], r["permit"]))


def _mark_replaced(c, old_ids: list[int], new_id: int) -> None:
    for oid in old_ids:
        if oid != new_id:
            c.execute("UPDATE files SET status='replaced' WHERE id=?", (oid,))


def delete_file(file_id: int) -> None:
    with db.connect() as c:
        row = c.execute("SELECT stored_name FROM files WHERE id=?", (file_id,)).fetchone()
        c.execute("DELETE FROM clerk_rows WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM soft_rows WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM files WHERE id=?", (file_id,))
    if row and row["stored_name"]:
        try:
            os.remove(os.path.join(db.DATA_DIR, "pdfs", row["stored_name"]))
        except FileNotFoundError:
            pass
