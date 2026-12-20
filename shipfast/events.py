from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

from .parsing import parse_datetime

EVENT_COLUMNS = ["event_id", "shipment_id", "type", "ts"]
METRICS_COLUMNS = ["shipment_id", "delivered_at", "transit_hours", "on_time"]
REQUIRED = ("event_id", "shipment_id", "type", "ts")


def _as_dt(val):
    if val is None or pd.isna(val):
        return None
    if isinstance(val, pd.Timestamp):
        return val.to_pydatetime().replace(tzinfo=None)
    return val.replace(tzinfo=None) if isinstance(val, dt.datetime) else parse_datetime(val)


def _as_date(val):
    if val is None or pd.isna(val):
        return None
    return val.date() if isinstance(val, (pd.Timestamp, dt.datetime)) else val if isinstance(val, dt.date) else None


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    files = sorted(pathlib.Path(folder).glob("*.jsonl"), key=lambda p: p.name)
    stats = {"files": len(files), "lines": 0, "bad_lines": 0, "duplicates": 0, "events": 0}
    seen, rows = set(), []

    for path in files:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                stats["lines"] += 1
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    stats["bad_lines"] += 1
                    continue
                if not isinstance(obj, dict) or any(
                    obj.get(k) is None or (isinstance(obj.get(k), str) and not obj[k].strip())
                    for k in REQUIRED
                ):
                    stats["bad_lines"] += 1
                    continue
                try:
                    ts = parse_datetime(obj["ts"])
                except ValueError:
                    stats["bad_lines"] += 1
                    continue
                if ts is None:
                    stats["bad_lines"] += 1
                    continue
                eid = str(obj["event_id"]).strip()
                if eid in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(eid)
                rows.append({
                    "event_id": eid,
                    "shipment_id": str(obj["shipment_id"]).strip(),
                    "type": str(obj["type"]).strip(),
                    "ts": ts,
                })

    rows.sort(key=lambda r: (r["ts"], r["event_id"]))
    stats["events"] = len(rows)
    events = pd.DataFrame(
        {col: pd.Series([r[col] for r in rows], dtype=object) if col == "ts" else [r[col] for r in rows]
         for col in EVENT_COLUMNS},
        columns=EVENT_COLUMNS,
    )
    return events, stats


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    delivered = {}
    if not events.empty:
        for ev in events.to_dict("records"):
            if ev["type"] == "delivered" and (ts := _as_dt(ev["ts"])) is not None:
                delivered.setdefault(ev["shipment_id"], []).append(ts)

    rows = []
    for rec in clean.to_dict("records"):
        sid = rec["shipment_id"]
        created = _as_dt(rec["created_at"])
        promised = _as_date(rec["promised_date"])
        deliv = None
        if rec["status"] != "cancelled" and created is not None:
            valid = [t for t in delivered.get(sid, ()) if t >= created]
            if valid:
                deliv = min(valid)
        hours = round((deliv - created).total_seconds() / 3600.0, 2) if deliv and created else None
        on_time = (deliv.date() <= promised) if deliv and promised else None
        rows.append({"shipment_id": sid, "delivered_at": deliv, "transit_hours": hours, "on_time": on_time})

    rows.sort(key=lambda r: r["shipment_id"])
    return pd.DataFrame(
        {col: pd.Series([r[col] for r in rows], dtype=object) if col != "shipment_id" else [r[col] for r in rows]
         for col in METRICS_COLUMNS},
        columns=METRICS_COLUMNS,
    )
