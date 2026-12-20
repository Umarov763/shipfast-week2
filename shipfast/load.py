from __future__ import annotations

import datetime as dt

try:
    import psycopg
except ImportError:
    psycopg = None

DDL = """
CREATE SCHEMA IF NOT EXISTS shipfast;
CREATE TABLE IF NOT EXISTS shipfast.shipments (
    shipment_id    text PRIMARY KEY,
    customer_phone text,
    carrier_code   text NOT NULL,
    origin_city    text NOT NULL,
    dest_city      text NOT NULL,
    created_at     timestamp NOT NULL,
    promised_date  date,
    weight_kg      numeric(10,3) NOT NULL,
    cost           numeric(14,2) NOT NULL,
    currency       char(3) NOT NULL,
    status         text NOT NULL,
    updated_at     timestamp NOT NULL
);
"""

upsert_sql = """
insert into shipfast.shipments (
    shipment_id, customer_phone, carrier_code, origin_city, dest_city,
    created_at, promised_date, weight_kg, cost, currency, status, updated_at
) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
on conflict (shipment_id) do update set
    customer_phone = excluded.customer_phone,
    carrier_code   = excluded.carrier_code,
    origin_city    = excluded.origin_city,
    dest_city      = excluded.dest_city,
    created_at     = excluded.created_at,
    promised_date  = excluded.promised_date,
    weight_kg      = excluded.weight_kg,
    cost           = excluded.cost,
    currency       = excluded.currency,
    status         = excluded.status,
    updated_at     = excluded.updated_at
where excluded.updated_at > shipfast.shipments.updated_at;
"""


def _param(val):
    if val is None or (isinstance(val, float) and val != val):
        return None
    if hasattr(val, "to_pydatetime"):
        return None if str(val) == "NaT" else val.to_pydatetime()
    return val.replace(tzinfo=None) if isinstance(val, dt.datetime) else val


def load_shipments(clean, dsn: str) -> None:
    if psycopg is None:
        raise RuntimeError("psycopg is required for postgres loading")
    cols = (
        "shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city",
        "created_at", "promised_date", "weight_kg", "cost", "currency", "status", "updated_at",
    )
    rows = [tuple(_param(rec[c]) for c in cols) for rec in clean.to_dict("records")] if not clean.empty else []
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            if rows:
                cur.executemany(upsert_sql, rows)
        conn.commit()
