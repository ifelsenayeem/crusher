"""One merged record per weighbridge ticket, built from the two reports.

Which report wins for each field (unless someone resolved it by hand):
- exists, tonnes, cash/credit, cash amount, permit  -> weighbridge software
- customer, vehicle, product, transporter, invoice, DC, shift, time -> clerk sheet
Any disagreement becomes an item in "Needs checking".
"""
from __future__ import annotations

import bisect
import re
from collections import defaultdict
from datetime import date, datetime

from . import db

_CLERK_DAYS: set = set()
_SOFT_RANGES: list = []
_SOFT_DAILY_DAYS: set = set()
INTERNAL_PRODUCTS = {"BOULDERS", "NOT ASSIGNED", "NOT ASSIG"}
ISSUE_LABELS = {
    "presence": "Ticket is in only one report",
    "customer": "Customer differs",
    "vehicle": "Vehicle number differs",
    "product": "Product differs",
    "net_t": "Tonnes differ",
}


def norm_name(s: str | None) -> str:
    s = (s or "").upper().strip()
    s = re.sub(r"\s*,\s*", ", ", s)
    return re.sub(r"\s+", " ", s)


def _key(s: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _same_party(full: str, short: str) -> bool:
    a, b = _key(full), _key(short)
    if not a or not b:
        return True
    return a.startswith(b) or b.startswith(a)


def _load():
    with db.connect() as c:
        global _CLERK_DAYS, _SOFT_RANGES, _SOFT_DAILY_DAYS
        _SOFT_DAILY_DAYS = {r[0] for r in c.execute("SELECT DISTINCT report_date FROM soft_rows WHERE source='daily'")}
        _CLERK_DAYS = {r[0] for r in c.execute("SELECT DISTINCT sheet_date FROM clerk_rows")}
        _SOFT_RANGES = [(r[0], r[1]) for r in c.execute(
            "SELECT DISTINCT f.date_from, f.date_to FROM soft_rows s JOIN files f ON f.id=s.file_id")]
        clerk = {r["ticket"]: dict(r) for r in c.execute("SELECT * FROM clerk_rows")}
        soft = {r["ticket"]: dict(r) for r in c.execute("SELECT * FROM soft_rows")}
        res = defaultdict(dict)
        for r in c.execute("SELECT * FROM resolutions"):
            res[r["ticket"]][r["field"]] = dict(r)
    return clerk, soft, res


def _estimate_day(t: int, known: list, known_t: list) -> str | None:
    """A ticket only in the monthly report has no date. Ticket numbers run in time order, so take the
    day of the ticket before it, or the one uncovered day between its neighbours if there is exactly one."""
    if not known:
        return None
    i = bisect.bisect_left(known_t, t)
    before = known[i - 1][1] if i > 0 else None
    after = known[i][1] if i < len(known) else None
    if before and after and before != after:
        a, b = date.fromisoformat(before), date.fromisoformat(after)
        gap = [(a.toordinal() + k) for k in range(1, (b - a).days)]
        covered = _CLERK_DAYS | _SOFT_DAILY_DAYS
        free = [date.fromordinal(o).isoformat() for o in gap if date.fromordinal(o).isoformat() not in covered]
        if len(free) == 1:
            return free[0]
    return before or after


def _expander(full_names):
    """Map a name the software cut short ("AMRUTHA C") to the clerk's full name, when only one fits."""
    fulls = sorted({norm_name(n) for n in full_names if n})
    keys = [(_key(f), f) for f in fulls]
    cache = {}

    def expand(short):
        k = _key(short)
        if k not in cache:
            hits = {f for kf, f in keys if k and kf.startswith(k)}
            cache[k] = hits.pop() if len(hits) == 1 else norm_name(short)
        return cache[k]
    return expand


def _blank(s: str) -> str:
    return "" if re.fullmatch(r"[\s.\-–—]*", s or "") else s


def build() -> list[dict]:
    clerk, soft, res = _load()
    full_customer = _expander(r["customer"] for r in clerk.values())
    full_transporter = _expander(r["transporter"] for r in clerk.values())
    full_destination = _expander(r["destination"] for r in clerk.values())

    # tickets with a known date, used to place monthly-only tickets (numbers run in time order)
    known = []
    for t, r in clerk.items():
        if r["out_at"]:
            known.append((t, r["out_at"][:10]))
    for t, r in soft.items():
        if r["report_date"] and t not in clerk:
            known.append((t, r["report_date"]))
    known.sort()
    known_t = [k[0] for k in known]

    out = []
    for t in sorted(set(clerk) | set(soft)):
        c, s, rz = clerk.get(t), soft.get(t), res.get(t, {})
        product = (c or s)["product"]
        tonnes = s["net_t"] if s else c["net_t"]
        if c and c["out_at"]:
            day, date_known = c["out_at"][:10], True
        elif s and s["report_date"]:
            day, date_known = s["report_date"], True
        else:
            day, date_known = _estimate_day(t, known, known_t), False

        rec = dict(
            ticket=t, date=day, date_estimated=not date_known,
            time=(c["out_at"][11:16] if c and c["out_at"] else None),
            shift=c["shift"] if c else None,
            customer=norm_name(c["customer"]) if c else full_customer(s["customer_short"]),
            product=norm_name(product),
            transporter=norm_name(c["transporter"]) if c else full_transporter(s["transporter_short"]),
            vehicle=(c or s)["vehicle"], destination=_blank(norm_name(c["destination"]) if c else full_destination(_blank(s["destination_short"]))),
            tonnes=round(tonnes or 0, 3),
            pay=(s["pay"] if s else None), cash_amount=(s["amount"] if s else 0) or 0,
            permit=s["permit"] if s else None,
            invoice_no=c["invoice_no"] if c else None, dc_no=(c or s)["dc_no"],
            in_clerk=bool(c), in_software=bool(s),
            software_source=s["source"] if s else None,
        )

        # what each report says, for the checking screen
        issues = []
        if c and s:
            if c["vehicle"] != s["vehicle"]:
                issues.append(("vehicle", c["vehicle"], s["vehicle"]))
            if not _same_party(c["customer"], s["customer_short"]):
                issues.append(("customer", c["customer"], s["customer_short"]))
            if _key(c["product"]) != _key(s["product"]) and not _key(c["product"]).startswith(_key(s["product"])):
                issues.append(("product", c["product"], s["product"]))
            if abs((c["net_t"] or 0) - (s["net_t"] or 0)) > 0.01:
                issues.append(("net_t", c["net_t"], s["net_t"]))

        internal = (rec["product"] in INTERNAL_PRODUCTS or rec["tonnes"] < 1
                    or "CANCEL" in rec["destination"] or rec["customer"].startswith("NOT AS"))
        rec["category"] = "internal" if internal else "sale"

        other_loaded = (rec["date"] in _CLERK_DAYS) if s else any(a <= (rec["date"] or "") <= b for a, b in _SOFT_RANGES)
        if bool(c) != bool(s) and not internal and other_loaded and date_known:
            only = "clerk sheet" if c else "weighbridge software"
            issues.append(("presence", f"only on {only}", None))

        # apply hand corrections
        rec["excluded"] = False
        open_issues = []
        for field, clerk_val, soft_val in issues:
            fix = rz.get(field)
            if fix:
                if field == "presence":
                    rec["excluded"] = fix["value"] == "exclude"
                elif field == "net_t":
                    rec["tonnes"] = float(fix["value"])
                else:
                    rec[field] = norm_name(fix["value"]) if field != "vehicle" else fix["value"]
            else:
                open_issues.append(dict(field=field, label=ISSUE_LABELS[field], clerk=clerk_val, software=soft_val))
        rec["issues"] = open_issues
        rec["resolved"] = [dict(field=f, **{k: v for k, v in r.items() if k in ("value", "note", "resolved_by", "resolved_at")})
                           for f, r in rz.items()]
        out.append(rec)
    return out


def in_range(rows, start: str | None, end: str | None, category: str | None = "sale", include_excluded=False):
    for r in rows:
        if category and r["category"] != category:
            continue
        if r["excluded"] and not include_excluded:
            continue
        if start and (r["date"] or "") < start:
            continue
        if end and (r["date"] or "") > end:
            continue
        yield r


def _group(rows, key, top=None):
    g = defaultdict(lambda: dict(trips=0, tonnes=0.0))
    for r in rows:
        k = r[key] or ("Not recorded" if key in ("shift", "destination") else "—")
        g[k]["trips"] += 1
        g[k]["tonnes"] += r["tonnes"]
    items = [dict(name=k, trips=v["trips"], tonnes=round(v["tonnes"], 2)) for k, v in g.items()]
    items.sort(key=lambda x: -x["tonnes"])
    return items[:top] if top else items


def dashboard(start: str | None, end: str | None) -> dict:
    rows = build()
    sale = list(in_range(rows, start, end))
    internal = list(in_range(rows, start, end, category="internal"))
    days = defaultdict(lambda: dict(trips=0, tonnes=0.0, cash=0.0))
    for r in sale:
        d = days[r["date"]]
        d["trips"] += 1
        d["tonnes"] += r["tonnes"]
        d["cash"] += r["cash_amount"] if r["pay"] == "CA" else 0
    daily = [dict(date=k, trips=v["trips"], tonnes=round(v["tonnes"], 2), cash=round(v["cash"]))
             for k, v in sorted(days.items()) if k]
    cash = [r for r in sale if r["pay"] == "CA"]
    open_issues = sum(len(r["issues"]) for r in in_range(rows, start, end, category=None, include_excluded=True))
    return dict(
        range=dict(start=start, end=end),
        totals=dict(
            trips=len(sale), tonnes=round(sum(r["tonnes"] for r in sale), 2), days=len(daily),
            avg_per_day=round(sum(r["tonnes"] for r in sale) / len(daily), 1) if daily else 0,
            cash_trips=len(cash), cash_tonnes=round(sum(r["tonnes"] for r in cash), 2),
            cash_amount=round(sum(r["cash_amount"] for r in cash)),
            credit_tonnes=round(sum(r["tonnes"] for r in sale if r["pay"] != "CA"), 2),
            internal_trips=len(internal), internal_tonnes=round(sum(r["tonnes"] for r in internal), 2),
            open_issues=open_issues,
            estimated_dates=sum(1 for r in sale if r["date_estimated"]),
        ),
        daily=daily,
        by_product=_group(sale, "product"),
        by_customer=_group(sale, "customer"),
        by_transporter=_group(sale, "transporter"),
        by_destination=_group(sale, "destination", top=12),
        by_shift=_group(sale, "shift"),
        by_vehicle=_group(sale, "vehicle", top=15),
        internal=_group(internal, "product"),
    )


def coverage() -> list[dict]:
    """Per day: which reports are loaded, and do they agree on totals."""
    rows = build()
    with db.connect() as c:
        clerk_days = {r["sheet_date"]: dict(r) for r in c.execute(
            """SELECT cr.sheet_date, f.filename, f.check_ok, f.printed_tonnes, f.tonnes
               FROM clerk_rows cr JOIN files f ON f.id = cr.file_id GROUP BY cr.sheet_date""")}
        soft_days = {r["report_date"]: dict(r) for r in c.execute(
            """SELECT sr.report_date, f.filename, f.check_ok FROM soft_rows sr JOIN files f ON f.id = sr.file_id
               WHERE sr.source='daily' GROUP BY sr.report_date""")}
    per_day = defaultdict(lambda: dict(trips=0, tonnes=0.0, issues=0, monthly_only=0))
    for r in rows:
        if not r["date"]:
            continue
        p = per_day[r["date"]]
        if r["category"] == "sale" and not r["excluded"]:
            p["trips"] += 1
            p["tonnes"] += r["tonnes"]
        p["issues"] += len(r["issues"])
        if r["software_source"] == "monthly" and not r["in_clerk"]:
            p["monthly_only"] += 1
    all_days = sorted(set(per_day) | set(clerk_days) | set(soft_days))
    out = []
    for d in all_days:
        cd, sd, p = clerk_days.get(d), soft_days.get(d), per_day[d]
        out.append(dict(date=d, clerk=bool(cd), software=bool(sd), trips=p["trips"], tonnes=round(p["tonnes"], 2),
                        issues=p["issues"], monthly_only=p["monthly_only"],
                        clerk_total_wrong=bool(cd and cd["check_ok"] == 0),
                        clerk_printed=cd["printed_tonnes"] if cd else None, clerk_rows_total=cd["tonnes"] if cd else None))
    return out


def resolve(ticket: int, field: str, value: str, note: str | None, user: str) -> None:
    if field not in ISSUE_LABELS:
        raise ValueError("unknown field")
    if field == "presence" and value not in ("keep", "exclude"):
        raise ValueError("presence must be keep or exclude")
    if field == "net_t":
        float(value)
    with db.connect() as c:
        c.execute("""INSERT INTO resolutions (ticket, field, value, note, resolved_by, resolved_at) VALUES (?,?,?,?,?,?)
                     ON CONFLICT(ticket, field) DO UPDATE SET value=excluded.value, note=excluded.note,
                     resolved_by=excluded.resolved_by, resolved_at=excluded.resolved_at""",
                  (ticket, field, value, note, user, datetime.now().isoformat(timespec="seconds")))


def unresolve(ticket: int, field: str) -> None:
    with db.connect() as c:
        c.execute("DELETE FROM resolutions WHERE ticket=? AND field=?", (ticket, field))
