from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pandas as pd

REPORT_COLUMNS = ["carrier_code", "carrier_name", "shipments", "delivered", "on_time_rate",
                  "avg_transit_hours", "revenue_usd"]


def _missing(val) -> bool:
    if val is None:
        return True
    try:
        return bool(pd.isna(val))
    except (TypeError, ValueError):
        return False


def carrier_report(clean: pd.DataFrame, metrics: pd.DataFrame, carriers: list[dict], get_rate) -> pd.DataFrame:
    by_sid = {m["shipment_id"]: m for m in metrics.to_dict("records")} if not metrics.empty else {}
    buckets = {
        c["code"].strip().upper(): {
            "name": c["name"], "shipments": 0, "delivered": 0,
            "ok": 0, "ok_n": 0, "hours": 0.0, "hours_n": 0, "rev": Decimal("0"),
        }
        for c in carriers
    }

    if not clean.empty:
        for rec in clean.to_dict("records"):
            if rec["status"] == "cancelled":
                continue
            b = buckets.get(str(rec["carrier_code"]).strip().upper())
            if not b:
                continue
            b["shipments"] += 1
            if m := by_sid.get(rec["shipment_id"]):
                if not _missing(m.get("delivered_at")):
                    b["delivered"] += 1
                    if not _missing(th := m.get("transit_hours")):
                        b["hours"] += float(th)
                        b["hours_n"] += 1
                if not _missing(ot := m.get("on_time")):
                    b["ok_n"] += 1
                    b["ok"] += int(bool(ot))
            created = rec["created_at"]
            day = created.date() if isinstance(created, (pd.Timestamp, dt.datetime)) else created
            rate = get_rate(day, str(rec["currency"]).strip().upper())
            b["rev"] += Decimal(str(rec["cost"])) / Decimal(str(rate))

    rows = [
        {
            "carrier_code": code,
            "carrier_name": b["name"],
            "shipments": b["shipments"],
            "delivered": b["delivered"],
            "on_time_rate": round(b["ok"] / b["ok_n"], 4) if b["ok_n"] else None,
            "avg_transit_hours": round(b["hours"] / b["hours_n"], 2) if b["hours_n"] else None,
            "revenue_usd": round(float(b["rev"]), 2) if b["shipments"] else 0.0,
        }
        for code, b in sorted(buckets.items())
    ]

    return pd.DataFrame(
        {col: pd.Series([r[col] for r in rows], dtype=object) if col in ("on_time_rate", "avg_transit_hours")
         else [r[col] for r in rows]
         for col in REPORT_COLUMNS},
        columns=REPORT_COLUMNS,
    )
