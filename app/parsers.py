"""Readers for the three PDF layouts posted in the Sale daily report group.

1. Clerk's daily sales sheet      ("DD-MM-YYYY DAY SALES", one row per truck)
2. Weighbridge software report     ("WEIGHMENT REPORT FROM d1 ... TO d1")
3. Monthly weighbridge report      (same layout, FROM d1 TO d2 with d1 != d2)

Files are identified by their content, never by their name.
Every reader also returns the report's own printed totals so the caller can
check that nothing was missed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, date

import pdfplumber


@dataclass
class ParsedReport:
    kind: str                      # clerk | software_daily | software_monthly | unknown
    date_from: date | None = None
    date_to: date | None = None
    rows: list[dict] = field(default_factory=list)
    unread_lines: list[str] = field(default_factory=list)
    printed_trips: int | None = None      # the report's own total trips
    printed_tonnes: float | None = None   # the report's own total tonnes
    printed_cash_amount: float | None = None
    pages: int = 0
    heading_date: date | None = None

    @property
    def parsed_tonnes(self) -> float:
        return round(sum(r["net_t"] for r in self.rows), 3)

    @property
    def check_ok(self) -> bool | None:
        """True when the rows we read add up to the totals printed in the report."""
        if self.printed_tonnes is None:
            return None
        # the reports' own totals leave out zero-tonne lines such as cancelled trips
        trips_ok = self.printed_trips is None or self.printed_trips == len([r for r in self.rows if r["net_t"] > 0])
        return trips_ok and abs(self.printed_tonnes - self.parsed_tonnes) < 0.05


def _d(s: str, fmt: str) -> date:
    return datetime.strptime(s, fmt).date()


def _clean(s) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\n", " ")).strip()


def _vehicle(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _num(s: str) -> float:
    s = (s or "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def identify(first_page_text: str) -> str:
    t = first_page_text or ""
    m = re.search(r"WEIGHMENT REPORT FROM (\d\d-\d\d-\d{4}).*?TO (\d\d-\d\d-\d{4})", t, re.S)
    if m:
        return "software_daily" if m.group(1) == m.group(2) else "software_monthly"
    if re.search(r"\d\d-\d\d-\d{4}\s+(DAY|NIGHT)\s+SALES", t) or ("NET WT" in t and "ROYALTY" in t):
        return "clerk"
    return "unknown"


def parse_pdf(path_or_file) -> ParsedReport:
    with pdfplumber.open(path_or_file) as pdf:
        first = pdf.pages[0].extract_text() or ""
        kind = identify(first)
        if kind == "clerk":
            rep = _parse_clerk(pdf, first)
        elif kind.startswith("software"):
            rep = _parse_software(pdf, kind)
        else:
            rep = ParsedReport(kind="unknown")
        rep.pages = len(pdf.pages)
        return rep


# ---------------------------------------------------------------- clerk sheet
def _parse_clerk(pdf, first_text: str) -> ParsedReport:
    rep = ParsedReport(kind="clerk")
    m = re.search(r"(\d\d-\d\d-\d{4})\s+(DAY|NIGHT)\s+SALES", first_text)
    if m:
        rep.date_from = rep.date_to = _d(m.group(1), "%d-%m-%Y")
    for page in pdf.pages:
        for table in page.extract_tables():
            for raw in table:
                c = [_clean(x) for x in raw]
                if len(c) >= 13 and c[0].isdigit() and c[3].isdigit():
                    out_at = None
                    try:
                        out_at = datetime.strptime(c[11], "%d-%m-%y %I:%M %p")
                    except ValueError:
                        pass
                    rep.rows.append(dict(
                        ticket=int(c[3]), dc_no=c[1], invoice_no=c[2], customer=c[4], product=c[5],
                        transporter=c[6], vehicle=_vehicle(c[7]), destination=c[8],
                        royalty_t=_num(c[9]), net_t=_num(c[10]),
                        out_at=out_at.isoformat(sep=" ") if out_at else None,
                        shift=c[12].upper() if c[12] else None,
                    ))
                elif len(c) >= 6 and c[0].isdigit():
                    # a row whose cells ran together in the PDF: read it from its text instead
                    row = _clerk_row_from_text(" ".join(x for x in c if x))
                    if row:
                        rep.rows.append(row)
                    else:
                        rep.unread_lines.append(" ".join(x for x in c if x))
                elif len(c) >= 2 and not c[0] and re.fullmatch(r"[\d.]+", c[-1] or "x") and rep.printed_tonnes is None:
                    # footer line holding the sheet's grand total: "  2051.760  2051.760"
                    vals = [x for x in c if re.fullmatch(r"\d+\.\d+", x or "")]
                    if len(vals) >= 1 and float(vals[-1]) > 0:
                        rep.printed_tonnes = float(vals[-1])
    # The heading is typed by hand and is sometimes wrong (a 25 Nov sheet headed 26 Nov),
    # so the sheet's day is the day most of its trucks left the weighbridge.
    days = [r["out_at"][:10] for r in rep.rows if r["out_at"]]
    if days:
        common = max(set(days), key=days.count)
        rep.heading_date = rep.date_from
        rep.date_from = rep.date_to = date.fromisoformat(common)
    # The text layer also carries "GRAND TOTAL <trips> <tonnes>"
    text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    g = re.search(r"GRAND TOTAL\s+(\d+)\s+([\d.]+)", text)
    if g:
        rep.printed_trips, rep.printed_tonnes = int(g.group(1)), float(g.group(2))
    return rep


PRODUCTS = r"WMM|GSB|M SAND|P SAND|W SAND|20MM|12MM|6MM|40MM|DUST|BOULDERS|NOT ASSIGNED"
_CLERK_RX = re.compile(
    r"^\d+ (\d*) ?(\d*) ?(\d+) (.+?) (" + PRODUCTS + r") (.+?) ([A-Z]{2}\s?\d{1,2}\s?[A-Z]{0,3}\s?\d{3,4}) (.*?) ?([\d.]+) ([\d.]+) "
    r"(\d\d-\d\d-\d\d \d\d:\d\d [AP]M) (DAY|NIGHT)$")


def _clerk_row_from_text(text: str) -> dict | None:
    m = _CLERK_RX.match(_clean(text))
    if not m:
        return None
    out_at = datetime.strptime(m.group(11), "%d-%m-%y %I:%M %p")
    return dict(ticket=int(m.group(3)), dc_no=m.group(1), invoice_no=m.group(2), customer=m.group(4),
                product=m.group(5), transporter=m.group(6), vehicle=_vehicle(m.group(7)),
                destination=m.group(8), royalty_t=_num(m.group(9)), net_t=_num(m.group(10)),
                out_at=out_at.isoformat(sep=" "), shift=m.group(12))


# -------------------------------------------------- weighbridge software report
# Column left edges in the software's fixed layout (points). Words are assigned
# to a column by where they start.
_COLS = [("ticket", 0), ("pay", 66), ("party", 82), ("product", 121), ("transporter", 178),
         ("vehicle", 234), ("dc_no", 298), ("net_t", 330), ("destination", 371),
         ("amount", 440), ("mnt", 481), ("permit", 510)]


def _col_of(x0: float) -> str:
    name = _COLS[0][0]
    for n, left in _COLS:
        if x0 >= left:
            name = n
    return name


def _parse_software(pdf, kind: str) -> ParsedReport:
    rep = ParsedReport(kind=kind)
    section = None
    summary_trips = summary_t = cash_amt = 0.0
    saw_summary = False
    for page in pdf.pages:
        text = page.extract_text() or ""
        m = re.search(r"WEIGHMENT REPORT FROM (\d\d-\d\d-\d{4}).*?TO\s+(\d\d-\d\d-\d{4})", text, re.S)
        if m and rep.date_from is None:
            rep.date_from, rep.date_to = _d(m.group(1), "%d-%m-%Y"), _d(m.group(2), "%d-%m-%Y")
        # group words into lines
        lines: dict[int, list] = {}
        for w in page.extract_words():
            lines.setdefault(round(w["top"]), []).append(w)
        for top in sorted(lines):
            ws = sorted(lines[top], key=lambda w: w["x0"])
            line = " ".join(w["text"] for w in ws)
            if line in ("REGULAR", "PENDING"):
                section = line
                continue
            if line in ("CREDIT SUMMARY", "CASH SUMMARY"):
                section = line
                saw_summary = True
                continue
            if section == "REGULAR" and re.match(r"^\d{3,7} (CR|CA)\b", line):
                cols: dict[str, list[str]] = {}
                for w in ws:
                    cols.setdefault(_col_of(w["x0"]), []).append(w["text"])
                g = {k: " ".join(v) for k, v in cols.items()}
                try:
                    row = dict(
                        ticket=int(g["ticket"]), pay=g.get("pay", ""), customer_short=g.get("party", ""),
                        product=g.get("product", ""), transporter_short=g.get("transporter", ""),
                        vehicle=_vehicle(g.get("vehicle", "")), dc_no=g.get("dc_no", ""),
                        net_t=_num(g["net_t"]), destination_short=g.get("destination", ""),
                        amount=_num(g.get("amount", "0")), permit=g.get("permit", ""),
                        report_date=rep.date_from.isoformat() if kind == "software_daily" and rep.date_from else None,
                    )
                    if not re.fullmatch(r"\d+(\.\d+)?", g["net_t"].replace(",", "")):
                        raise ValueError("tonnes column unreadable")
                    rep.rows.append(row)
                except (KeyError, ValueError):
                    rep.unread_lines.append(line)
            elif section in ("CREDIT SUMMARY", "CASH SUMMARY"):
                # party rows end with: <trips> <qty> <net> <amount>
                sm = re.search(r"\s(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d,]+)$", line)
                if sm and not line.startswith("PARTY") and re.search(r"[A-Z]", line.split(sm.group(0))[0] if sm.group(0) in line else line):
                    lead = line[: line.rfind(sm.group(0))].strip()
                    if lead:  # a party row, not the section total
                        summary_trips += int(sm.group(1))
                        summary_t += float(sm.group(3))
                        if section == "CASH SUMMARY":
                            cash_amt += _num(sm.group(4))
    if saw_summary:
        rep.printed_trips, rep.printed_tonnes = int(summary_trips), round(summary_t, 3)
        rep.printed_cash_amount = cash_amt
    return rep
