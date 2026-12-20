from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import sys

import pandas as pd

from .api import ApiClient
from .cleaning import CLEAN_COLUMNS, REJECT_COLUMNS, clean_shipments, load_reference, read_shipments
from .events import METRICS_COLUMNS, delivery_metrics, read_events
from .load import load_shipments
from .report import REPORT_COLUMNS, carrier_report


def _missing(val) -> bool:
    if val is None:
        return True
    try:
        return bool(pd.isna(val))
    except (TypeError, ValueError):
        return False


def _fmt_dt(val) -> str:
    if _missing(val):
        return ""
    val = val.to_pydatetime() if isinstance(val, pd.Timestamp) else val
    return val.strftime("%Y-%m-%d %H:%M:%S") if isinstance(val, dt.datetime) else str(val)


def _fmt_date(val) -> str:
    if _missing(val):
        return ""
    val = val.date() if isinstance(val, (pd.Timestamp, dt.datetime)) else val
    return val.strftime("%Y-%m-%d") if isinstance(val, dt.date) else str(val)


def _fmt_num(val, n: int) -> str:
    return "" if _missing(val) else f"{val:.{n}f}"


def _write_csv(path: pathlib.Path, cols: list[str], rows: list[list]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--dsn")
    a = ap.parse_args(argv)

    data_dir, out_dir = pathlib.Path(a.data), pathlib.Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    carriers, cities = load_reference(data_dir)
    raw = read_shipments(data_dir / "shipments.csv")
    clean, rejects = clean_shipments(raw, carriers, cities)
    events, ev_stats = read_events(data_dir / "events")
    metrics = delivery_metrics(clean, events)

    client = ApiClient(a.api_url, a.api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)
    customers = client.get_all_customers()

    if a.dsn:
        load_shipments(clean, a.dsn)

    _write_csv(out_dir / "clean_shipments.csv", CLEAN_COLUMNS, [
        [r["shipment_id"], "" if _missing(r["customer_phone"]) else r["customer_phone"],
         r["carrier_code"], r["origin_city"], r["dest_city"], _fmt_dt(r["created_at"]),
         _fmt_date(r["promised_date"]), _fmt_num(r["weight_kg"], 3), _fmt_num(r["cost"], 2),
         r["currency"], r["status"], _fmt_dt(r["updated_at"])]
        for r in clean.to_dict("records")
    ])
    _write_csv(out_dir / "rejects.csv", REJECT_COLUMNS, [
        [r["row"], r["shipment_id"], r["reason"]] for r in rejects.to_dict("records")
    ])
    _write_csv(out_dir / "delivery_metrics.csv", METRICS_COLUMNS, [
        [r["shipment_id"], _fmt_dt(r["delivered_at"]), _fmt_num(r["transit_hours"], 2),
         "" if _missing(r["on_time"]) else ("true" if bool(r["on_time"]) else "false")]
        for r in metrics.to_dict("records")
    ])
    _write_csv(out_dir / "carrier_report.csv", REPORT_COLUMNS, [
        [r["carrier_code"], r["carrier_name"], r["shipments"], r["delivered"],
         _fmt_num(r["on_time_rate"], 4), _fmt_num(r["avg_transit_hours"], 2), _fmt_num(r["revenue_usd"], 2)]
        for r in report.to_dict("records")
    ])

    by_reason = {r: int((rejects["reason"] == r).sum()) for r in sorted(rejects["reason"].unique())} if not rejects.empty else {}
    summary = {
        "rows_read": int(len(raw)),
        "clean": int(len(clean)),
        "rejected": int(len(rejects)),
        "rejects_by_reason": by_reason,
        "events": ev_stats,
        "customers": int(len(customers)),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
