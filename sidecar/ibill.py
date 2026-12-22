"""
Parsers for the InteractiveBill ("ibill") JSON APIs.

Source: https://miportal.tecoenergy.com/api/ibill/webcomponents/v1/Post/<Component>
(called inside the authenticated browser context by the sidecar). These return
clean, structured data — far better than scraping. Verified against captured
fixtures (tests/test_ibill.py).

Components used:
  MeterData            -> service period (DAP_StartDate/EndDate), reads, total kWh, $
  ChargeDetails        -> "Service Period: mm/dd/yyyy - mm/dd/yyyy" + line items
  BillSelector         -> list of every bill {label, invoice_id}
  meterDataMonthlyUsage-> per-month actual kWh + cost + days + temp
  meterDataDailyUsage  -> per-day actual kWh + temp
"""
from __future__ import annotations

import re

from datetime import date, datetime

try:
    from .models import BillRecord, DailyUsage, MonthlyUsage
except ImportError:  # standalone (tests)
    from models import BillRecord, DailyUsage, MonthlyUsage  # type: ignore


def _num(text) -> float | None:
    """'4,121 kWh' / '749.31' / '3,832.0' -> float."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text)
    cleaned = "".join(c for c in s if c.isdigit() or c in ".-")
    if cleaned in ("", "-", ".", "-."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _int(text) -> int | None:
    """'29 Days' / '30' -> int."""
    n = _num(text)
    return int(n) if n is not None else None


def _date_yyyymmdd(s: str | None) -> date | None:
    if not s or len(str(s)) != 8 or not str(s).isdigit():
        return None
    try:
        return datetime.strptime(str(s), "%Y%m%d").date()
    except ValueError:
        return None


def _date_mdy(s: str | None) -> date | None:
    if not s:
        return None
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _date_text(s: str | None) -> date | None:
    """'April 17 2026' / 'May 2025' -> date (1st if no day)."""
    if not s:
        return None
    for fmt in ("%B %d %Y", "%b %d %Y", "%B %Y", "%b %Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _total(values):
    """Sum, ignoring blanks; None when there is nothing to sum."""
    present = [v for v in values if v is not None]
    return round(sum(present), 3) if present else None


def _read_delta(row: dict, index: int) -> float | None:
    """Meter units used on one row. A replacement meter starts from zero."""
    prev, curr = _num(row.get("PreviousReading")), _num(row.get("CurrentReading"))
    if prev is None and index > 0:
        prev = 0.0
    if prev is None or curr is None or curr < prev:
        return None
    return curr - prev


# --------------------------------------------------------------------------- #
# MeterData -> service period / reads / total kWh / cost (for the selected bill)
# --------------------------------------------------------------------------- #
def parse_meter_data(payload: dict, invoice_id: str | None = None) -> BillRecord | None:
    table = (payload or {}).get("MeterTabel") or []
    electric = next((m for m in table if str(m.get("Service", "")).lower() == "electric"),
                    table[0] if table else None)
    if not electric:
        return None
    # A meter swap mid-period splits one bill into several rows: the old meter's
    # final read, then the new meter (blank PreviousReading, i.e. starting at 0).
    # Usage and days are per row; BilledAmount repeats the whole bill on each.
    rows = [m for m in table if m.get("Service") == electric.get("Service")]
    start = _date_yyyymmdd(electric.get("DAP_StartDate"))
    end = _date_yyyymmdd(electric.get("DAP_EndDate"))
    kwh = _total(_num(m.get("TotalUsed")) for m in rows)
    amounts = [_num(m.get("BilledAmount")) for m in rows]
    cost = amounts[0] if len(set(amounts)) == 1 else _total(amounts)
    days = _int(electric.get("BillingPeriod"))
    if len(rows) > 1:
        days = _total(_int(m.get("BillingPeriod")) for m in rows)
        if days is not None and start and end and days > (end - start).days + 1:
            days = max(_int(m.get("BillingPeriod")) or 0 for m in rows)
    volume = _total(_read_delta(m, i) for i, m in enumerate(rows))
    cpk = round(cost / kwh, 5) if (cost is not None and kwh) else None
    return BillRecord(
        bill_date=None,
        amount=cost,
        due_date=None,
        invoice_id=invoice_id,
        service_period_start=start,
        service_period_end=end,
        service_days=days,
        kwh_used=kwh,
        cost=cost,
        cost_per_kwh=cpk,
        meter_number=str(electric.get("MeterNumber")) if electric.get("MeterNumber") else None,
        previous_reading=_num(electric.get("PreviousReading")),
        current_reading=_num(rows[-1].get("CurrentReading")),
        volume=volume,
        segments=len(rows),
    )


# --------------------------------------------------------------------------- #
# ChargeDetails -> service-period dates (cross-check) + total
# --------------------------------------------------------------------------- #
def parse_charge_details_service_period(payload: dict) -> tuple[date | None, date | None]:
    """Walk the nested Section tree, pull the two dates after 'Service Period:'."""
    dates: list[date] = []
    seen_label = False

    def walk(node):
        nonlocal seen_label
        if isinstance(node, dict):
            label = (node.get("Lable") or node.get("Label") or "")
            val = node.get("Value") or ""
            if "service period" in str(label).lower() or "service period" in str(val).lower():
                seen_label = True
            if seen_label and len(dates) < 2:
                d = _date_mdy(str(val))
                if d:
                    dates.append(d)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    start = dates[0] if len(dates) > 0 else None
    end = dates[1] if len(dates) > 1 else None
    return start, end


def parse_charge_total(payload) -> float | None:
    """The bill's "Total Current Month's Charges", taxes and fees included."""
    if isinstance(payload, dict):
        label = str(payload.get("Lable") or payload.get("Label") or "")
        if "total current month" in label.lower():
            amount = _num(payload.get("Value"))
            if amount is not None:
                return amount
        children = payload.values()
    elif isinstance(payload, list):
        children = payload
    else:
        return None
    for child in children:
        found = parse_charge_total(child)
        if found is not None:
            return found
    return None


def total_labels(payload, out=None) -> list:
    """Diagnostic for a missing total: only the label texts that mention "total".

    Never the neighbouring fields (amounts, account details), and digits are
    masked in case a label embeds one.
    """
    out = [] if out is None else out
    if isinstance(payload, dict):
        for v in payload.values():
            total_labels(v, out)
    elif isinstance(payload, list):
        for v in payload:
            total_labels(v, out)
    elif isinstance(payload, str) and "total" in payload.lower():
        out.append(re.sub(r"\d", "#", payload[:60]))
    return out


# --------------------------------------------------------------------------- #
# BillSelector -> [{label, invoice_id}]
# --------------------------------------------------------------------------- #
def parse_bill_selector(payload: dict) -> list[dict]:
    out = []
    for b in (payload or {}).get("bills", []):
        d = _date_text((b.get("lable") or "").replace(",", ""))
        out.append({
            "label": b.get("lable") or b.get("label"),
            "bill_date": d.isoformat() if d else None,  # ISO string -> JSON-safe
            "invoice_id": str(b.get("value")) if b.get("value") is not None else None,
        })
    return out


# --------------------------------------------------------------------------- #
# meterDataMonthlyUsage -> MonthlyUsage[] (actual kWh + cost)
# --------------------------------------------------------------------------- #
def parse_monthly_usage(payload: dict) -> list[MonthlyUsage]:
    rows = (payload or {}).get("MonthlyUsage", {}).get("MonthlyDetails", []) or []
    out: list[MonthlyUsage] = []
    for r in rows:
        out.append(MonthlyUsage(
            month=r.get("FullDate") or r.get("Perioddate") or "",
            total_kwh=_num(r.get("Usage")),
            cost=_num(r.get("Cost")),
            days=_int(r.get("Days")),
            temperature=_num(r.get("Temperature")),
        ))
    return out


# --------------------------------------------------------------------------- #
# meterDataDailyUsage -> DailyUsage[] (actual daily kWh)
# --------------------------------------------------------------------------- #
def parse_daily_usage(payload: dict) -> list[DailyUsage]:
    rows = (payload or {}).get("DailyUsage", {}).get("DailyDetails", []) or []
    out: list[DailyUsage] = []
    for r in rows:
        out.append(DailyUsage(
            date=_date_text(r.get("FullDate")),
            kwh=_num(r.get("Usage")),
            temperature=_num(r.get("Temperature")),
            estimated=str(r.get("status", "A")).upper() != "A",
        ))
    return out
