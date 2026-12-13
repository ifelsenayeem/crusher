"""SQLite storage. One file on disk (DATA_DIR/a1sales.db); back it up by copying it."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "data"))
DB_PATH = os.path.join(DATA_DIR, "a1sales.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  sha256 TEXT UNIQUE NOT NULL,
  filename TEXT NOT NULL,
  stored_name TEXT,
  kind TEXT NOT NULL,              -- clerk | software_daily | software_monthly | unknown
  date_from TEXT, date_to TEXT,
  pages INTEGER, rows INTEGER, tonnes REAL,
  printed_trips INTEGER, printed_tonnes REAL, printed_cash REAL,
  check_ok INTEGER,                -- 1 rows add up to the report's printed totals, 0 they don't, NULL no totals
  unread_lines TEXT,               -- JSON list of lines that could not be read
  status TEXT NOT NULL,            -- loaded | replaced | duplicate | not_a_report
  uploaded_at TEXT NOT NULL, uploaded_by TEXT
);
CREATE TABLE IF NOT EXISTS clerk_rows (
  ticket INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id),
  sheet_date TEXT NOT NULL,
  dc_no TEXT, invoice_no TEXT, customer TEXT, product TEXT, transporter TEXT,
  vehicle TEXT, destination TEXT, royalty_t REAL, net_t REAL, out_at TEXT, shift TEXT
);
CREATE INDEX IF NOT EXISTS clerk_date ON clerk_rows(sheet_date);
CREATE TABLE IF NOT EXISTS soft_rows (
  ticket INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id),
  source TEXT NOT NULL,            -- daily | monthly
  report_date TEXT,                -- known for daily reports only
  pay TEXT, customer_short TEXT, product TEXT, transporter_short TEXT, vehicle TEXT,
  dc_no TEXT, net_t REAL, destination_short TEXT, amount REAL, permit TEXT
);
CREATE INDEX IF NOT EXISTS soft_date ON soft_rows(report_date);
CREATE TABLE IF NOT EXISTS resolutions (
  ticket INTEGER NOT NULL,
  field TEXT NOT NULL,             -- presence | customer | vehicle | product | net_t
  value TEXT NOT NULL,             -- the value to use (or keep/exclude for presence)
  note TEXT,
  resolved_by TEXT, resolved_at TEXT NOT NULL,
  PRIMARY KEY (ticket, field)
);
"""


def init() -> None:
    os.makedirs(os.path.join(DATA_DIR, "pdfs"), exist_ok=True)
    with connect() as c:
        c.executescript(SCHEMA)


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
