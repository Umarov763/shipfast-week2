from __future__ import annotations

import json
import pathlib

import pandas as pd

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight

CLEAN_COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
                 "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]
REJECT_COLUMNS = ["row", "shipment_id", "reason"]
VALID_STATUSES = {"created", "in_transit", "delivered", "cancelled", "lost"}
_OBJ_COLS = {"customer_phone", "created_at", "promised_date", "cost", "updated_at"}


def load_reference(data_dir) -> tuple[list[dict], dict]:
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


def _norm_status(value: str) -> str:
    s = value.strip().lower().replace("-", "_").replace(" ", "_")
    return "cancelled" if s == "canceled" else s


def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    carrier_codes = {c["code"].strip().upper() for c in carriers}
    city_map = {
        name.strip().casefold(): canon
        for canon, aliases in cities.items()
        for name in [canon, *aliases]
    }

    rejects_rows = []
    latest = {}

    for i, rec in enumerate(raw.to_dict("records"), start=1):
        sid = str(rec.get("shipment_id", "")).strip()
        if not sid:
            rejects_rows.append({"row": i, "shipment_id": "", "reason": "MISSING_ID"})
            continue
        upd = parse_datetime(rec.get("updated_at", ""))
        if sid not in latest or upd >= latest[sid][1]:
            latest[sid] = (i, upd, rec)

    clean_rows = []
    for sid, (i, upd, rec) in latest.items():
        try:
            created = parse_datetime(rec.get("created_at", ""))
            promised = parse_date(rec.get("promised_date", ""))
        except ValueError:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_DATE"})
            continue
        if created is None:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_DATE"})
            continue

        try:
            weight = parse_weight(rec.get("weight_kg", ""))
        except ValueError:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_WEIGHT"})
            continue
        if weight is None or weight <= 0:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_WEIGHT"})
            continue

        try:
            cost = parse_amount(rec.get("cost", ""))
        except ValueError:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_COST"})
            continue
        if cost is None or cost <= 0:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_COST"})
            continue

        code = str(rec.get("carrier_code", "")).strip().upper()
        if code not in carrier_codes:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "UNKNOWN_CARRIER"})
            continue

        origin = city_map.get(str(rec.get("origin_city", "")).strip().casefold())
        dest = city_map.get(str(rec.get("dest_city", "")).strip().casefold())
        if origin is None or dest is None:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "UNKNOWN_CITY"})
            continue

        status = _norm_status(str(rec.get("status", "")))
        if status not in VALID_STATUSES:
            rejects_rows.append({"row": i, "shipment_id": sid, "reason": "BAD_STATUS"})
            continue

        clean_rows.append({
            "shipment_id": sid,
            "customer_phone": normalize_phone(rec.get("customer_phone", "")),
            "carrier_code": code,
            "origin_city": origin,
            "dest_city": dest,
            "created_at": created,
            "promised_date": promised,
            "weight_kg": weight,
            "cost": cost,
            "currency": str(rec.get("currency", "")).strip().upper(),
            "status": status,
            "updated_at": upd,
        })

    clean_rows.sort(key=lambda r: r["shipment_id"])
    rejects_rows.sort(key=lambda r: r["row"])

    clean = pd.DataFrame(
        {
            col: pd.Series([r[col] for r in clean_rows], dtype=object)
            if col in _OBJ_COLS
            else [r[col] for r in clean_rows]
            for col in CLEAN_COLUMNS
        },
        columns=CLEAN_COLUMNS,
    )
    rejects = pd.DataFrame(rejects_rows, columns=REJECT_COLUMNS)
    if rejects.empty:
        rejects["row"] = rejects["row"].astype(int)
    return clean, rejects
