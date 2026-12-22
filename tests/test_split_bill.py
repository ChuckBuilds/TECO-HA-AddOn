"""
A meter swap splits one bill into two MeterData rows. No network. Run:

    python tests/test_split_bill.py
"""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sidecar"))

import ibill  # noqa: E402


def row(service, days, prev, curr, used, amount="338.06"):
    return {"Service": service, "DAP_StartDate": "20260310", "DAP_EndDate": "20260408",
            "BillingPeriod": days, "PreviousReading": prev, "CurrentReading": curr,
            "TotalUsed": used, "BilledAmount": amount}


def test_electric_meter_swap():
    bill = ibill.parse_meter_data({"MeterTabel": [
        row("Electric", "2 Days", "29,139", "29,745", "606 kWh"),
        row("Electric", "28 Days", "", "1,272", "1,272 kWh")]})
    assert bill.kwh_used == 1878
    assert bill.cost == 338.06          # repeated on both rows, not doubled
    assert bill.service_days == 30
    assert bill.volume == 1878
    assert (bill.previous_reading, bill.current_reading) == (29139, 1272)
    assert bill.segments == 2


def test_gas_meter_swap():
    bill = ibill.parse_meter_data({"MeterTabel": [
        row("Gas", "6 Days", "6,238", "6,240", "2.1 Therms", "50.50"),
        row("Gas", "25 Days", "", "9", "9.3 Therms", "50.50")]})
    assert bill.kwh_used == 11.4
    assert bill.volume == 11
    assert bill.cost == 50.5


def test_single_row_unchanged():
    bill = ibill.parse_meter_data({"MeterTabel": [
        row("Electric", "29 Days", "100", "200", "100 kWh", "20.00")]})
    assert (bill.kwh_used, bill.cost, bill.service_days, bill.volume) == (100, 20, 29, 100)


def test_late_swap_is_refetched_and_normal_bill_is_not():
    os.environ.setdefault("CACHE_DIR", tempfile.mkdtemp(prefix="teco-splittest-"))
    import teco_auth_sidecar as T
    period = {"service_period_start": "2026-03-10", "service_period_end": "2026-04-08"}
    assert T._missed_split(dict(period, service_days=27))       # 3-day second row lost
    assert not T._missed_split(dict(period, service_days=30))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
