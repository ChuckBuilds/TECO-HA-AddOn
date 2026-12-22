"""
Bill archive and daily-window regressions. No network, no browser. Run:

    python tests/test_bill_cache.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sidecar"))
os.environ["CACHE_DIR"] = tempfile.mkdtemp(prefix="teco-cachetest-")

import teco_auth_sidecar as T  # noqa: E402


class FakePage:
    url = "https://account.tecoenergy.com/"

    def __init__(self):
        self.account = "ELEC"

    async def goto(self, *a, **k):
        pass

    async def content(self):
        return f'<input id="contractAccountId" value="{self.account}">'


def session(bill):
    s = T.TecoSession()
    s._cache = {"1": bill}
    s._primary_account = "ELEC"
    s._page = FakePage()
    seen = []

    async def noop():
        return None

    async def accounts():
        return [{"id": "ELEC"}, {"id": "GAS"}]

    async def select(caid):
        s._page.account = caid
        return True

    async def detail(caid, invoice_id):
        seen.append(caid)
        return {"invoice_id": invoice_id, "service_period_start": "2026-01-01",
                "kwh_used": 10, "daily_usage": []}

    s._ensure_session, s._list_accounts = noop, accounts
    s._select_by_id, s._bill_detail, s._select_account = select, detail, noop
    return s, seen


def test_recent_days_do_not_move_the_daily_window():
    s = T.TecoSession()
    s._cache = {"1": {"daily_usage": [{"date": "2026-11-30", "kwh": 1}]}}
    s._recent_daily = [{"date": "2026-12-20", "kwh": 1}]
    assert s._latest_daily_date() == date(2026, 11, 30)


def test_reassemble_uses_the_owning_account():
    s, seen = session({"account_id": "GAS", "service": "gas", "label": "Jan"})
    out = asyncio.run(s.reassemble_bill("1"))
    assert seen == ["GAS"], seen
    assert (out["account_id"], out["service"], out["label"]) == ("GAS", "gas", "Jan"), out


def test_blank_bill_is_not_counted_as_data():
    assert not T._has_bill_data({"service_period_start": None, "kwh_used": None})
    assert T._has_bill_data({"service_period_start": None, "kwh_used": 0.0})


def test_reassemble_keeps_archive_when_teco_returns_nothing():
    good = {"account_id": "ELEC", "kwh_used": 5}
    s, _ = session(dict(good))

    async def blank(caid, invoice_id):
        return {"service_period_start": None, "kwh_used": None}

    s._bill_detail = blank
    try:
        asyncio.run(s.reassemble_bill("1"))
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected a failure")
    assert s._cache["1"] == good


def test_partial_refetch_keeps_archived_fields():
    s, _ = session({"account_id": "ELEC", "kwh_used": 5, "cost": 1.5, "service_days": 30,
                    "daily_usage": [{"date": "2026-01-01"}, {"date": "2026-01-02"}]})

    async def partial(caid, invoice_id):
        return {"service_period_start": "2026-01-01", "kwh_used": None, "cost": None,
                "service_days": None, "daily_usage": []}

    s._bill_detail = partial
    out = asyncio.run(s.reassemble_bill("1"))
    assert (out["kwh_used"], out["cost"], out["service_days"]) == (5, 1.5, 30), out
    assert len(out["daily_usage"]) == 2, out


def test_unanswered_status_publishes_no_entity():
    ids = [e for e, _, _ in T.ha_publish._sensor_payloads(
        {"flags": {"autopay": None, "paperless": False}, "account": {}, "bills": []})]
    assert "binary_sensor.teco_autopay" not in ids, ids
    assert "sensor.teco_account_status" not in ids, ids
    assert "binary_sensor.teco_paperless" in ids, ids


def test_missing_account_id_does_not_merge_accounts():
    s, _ = session({"account_id": "GAS"})
    s._accounts = [{"id": "ELEC"}, {"id": "GAS"}]
    s._page.account = ""
    try:
        asyncio.run(s._fetch_current_account())
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected a failure")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
