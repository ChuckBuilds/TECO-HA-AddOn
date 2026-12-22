"""
The charged total (taxes and fees) is read from ChargeDetails. No network. Run:

    python tests/test_bill_totals.py
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sidecar"))

import ibill  # noqa: E402


def test_total_is_found_when_nested():
    payload = {"Sections": [{"Lines": [{"Lable": "City Tax", "Value": "$1.00"},
                                       {"Lable": "Total Current Month's Charges",
                                        "Value": "$1,234.56"}]}]}
    assert ibill.parse_charge_total(payload) == 1234.56


def test_missing_total_is_none():
    assert ibill.parse_charge_total({"Sections": [{"Lable": "City Tax", "Value": "$1"}]}) is None
    assert ibill.parse_charge_total({}) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
